"""Daily threat intelligence summary generation and archival."""
from datetime import datetime, timedelta
from typing import Optional
from contextlib import closing
import os
import json

from config import Config
from logging_config import logger
from database import Database
from cache import get_cache
from ai_client import get_ai_client_for_role
from utils import send_teams_notification
import feedparser

db = Database()


def _normalize_markdown(text: str) -> str:
    """
    Normalize markdown list indentation to consistent 2-space levels.

    The AI sometimes produces inconsistent indentation (tabs, 4 spaces, etc.).
    This function ensures all list items use exactly 2 spaces per nesting level,
    which is the markdown-it standard for nested lists.
    """
    lines = text.split('\n')
    result = []
    in_list = False
    list_stack = []  # tracks indent levels encountered in current list block

    for line in lines:
        # Detect list items: optional leading whitespace + "- " or "* "
        stripped = line.lstrip()
        if stripped.startswith('- ') or stripped.startswith('* '):
            raw_indent = len(line) - len(stripped)
            content = stripped[2:]  # remove "- " or "* "

            if not in_list:
                # Starting a new list — reset tracking
                in_list = True
                list_stack = [raw_indent]

            # Determine nesting level
            if raw_indent > list_stack[-1]:
                # Deeper nesting — new level
                list_stack.append(raw_indent)
            elif raw_indent < list_stack[-1]:
                # Shallower — pop levels until we match
                while len(list_stack) > 1 and raw_indent < list_stack[-1]:
                    list_stack.pop()
                # If still not matching, push it
                if raw_indent != list_stack[-1]:
                    list_stack.append(raw_indent)

            depth = list_stack.index(raw_indent) if raw_indent in list_stack else len(list_stack) - 1
            normalized = '  ' * depth + '- ' + content
            result.append(normalized)
        else:
            # Not a list item
            if in_list:
                in_list = False
                list_stack = []
            result.append(line)

    return '\n'.join(result)


def fetch_cisa_context():
    """Fetches the latest CISA Known Exploited Vulnerabilities context."""
    logger.info("Fetching CISA context...")
    try:
        from utils import safe_get, BROWSER_USER_AGENT
        # Explicit timeout + SSRF/size guard (feedparser on a bare URL had none)
        body = safe_get(Config.CISA_KEV_URL, timeout=Config.RSS_TIMEOUT,
                        max_bytes=20 * 1024 * 1024,
                        headers={"User-Agent": BROWSER_USER_AGENT})
        feed = feedparser.parse(body)
        entries = feed.entries[:15] if hasattr(feed, 'entries') else []
        cisa_summary = "\n".join([
            f"- {entry.title}: {entry.get('summary', '')[:200]}"
            for entry in entries
        ])
        return cisa_summary if cisa_summary else "No recent CISA data available."
    except Exception as e:
        logger.warning(f"CISA fetch failed: {e}")
        return "No recent CISA data available."


def cache_synthesis_report(summary_text, topics, articles_hash, report_date: str = None):
    """Saves the synthesis report to the cache for the web interface.

    Writes through the shared ResponseCache singleton so this cannot
    clobber (or be clobbered by) concurrent analysis-cache writes — the
    previous direct file read-modify-write raced with ResponseCache and
    could corrupt or lose entries.
    """
    cache_key = f"synthesis:{articles_hash}"
    today = datetime.now().strftime("%Y-%m-%d")
    entry = {
        "type": "synthesis",
        "content": summary_text,
        "articles_count": len(topics),
        # generated_date = the day the report covers, not the day it ran
        "generated_date": report_date or today,
        "timestamp": datetime.now().isoformat(),
        "created_at": today,
        "response": summary_text  # Keep for backward compatibility
    }
    try:
        get_cache().set_entry(cache_key, entry)
        logger.info(f"Synthesis report cached with key: {cache_key}")
    except Exception as e:
        logger.error(f"Failed to cache synthesis report: {e}")


def archive_report_locally(markdown_text):
    """Saves the daily summary as a standalone Markdown file."""
    folder_name = "reports"
    os.makedirs(folder_name, exist_ok=True)

    current_date = datetime.now().strftime("%Y-%m-%d")
    filename = f"{folder_name}/summary_{current_date}.md"

    try:
        with open(filename, "w", encoding="utf-8") as f:
            f.write(markdown_text)
        logger.info(f"Report archived: {filename}")
        return filename
    except Exception as e:
        logger.error(f"Failed to archive report: {e}")
        return None


def clean_old_topics(hours_limit=72):
    """Removes old INACTIVE topics to keep database manageable.
    
    A topic is preserved ONLY if it meets BOTH conditions:
    1. Has enough articles (>= TRENDING_TOPIC_MIN_ARTICLES)
    2. Has at least one article created within the retention period
    
    Topics that are old AND have no recent articles are marked as processed.
    """
    limit_date = (datetime.now() - timedelta(hours=hours_limit)).strftime("%Y-%m-%d")
    removed_count = 0

    try:
        import sqlite3
        # closing() guarantees the connection is actually closed
        # (`with sqlite3.connect(...)` only commits/rolls back).
        with closing(sqlite3.connect(db.db_file)) as conn:
            cursor = conn.cursor()
            # Get old topics that are NOT actively trending
            # A topic is "active" if it has enough articles AND at least one recent
            cursor.execute("""
                SELECT DISTINCT t.id FROM topics t
                JOIN article_topics at ON t.id = at.topic_id
                JOIN articles a ON at.article_id = a.id
                WHERE a.created_at < ?
                AND t.id NOT IN (
                    -- Exclude topics that are BOTH trending AND have recent articles
                    SELECT t2.id FROM topics t2
                    JOIN article_topics at2 ON t2.id = at2.topic_id
                    JOIN articles a2 ON at2.article_id = a2.id
                    GROUP BY t2.id
                    HAVING COUNT(at2.article_id) >= ?
                       AND MAX(a2.created_at) >= ?
                )
            """, (limit_date, Config.TRENDING_TOPIC_MIN_ARTICLES, limit_date))

            old_topic_ids = [row[0] for row in cursor.fetchall()]

            # Mark old topics as processed
            if old_topic_ids:
                placeholders = ",".join("?" * len(old_topic_ids))
                cursor.execute(f"""
                    UPDATE topics
                    SET processed_for_summary = 1
                    WHERE id IN ({placeholders})
                """, old_topic_ids)
                conn.commit()
                removed_count = len(old_topic_ids)

        logger.info(f"Database cleaned: {removed_count} old INACTIVE topics marked (older than {hours_limit}h). Active trending topics preserved.")

    except Exception as e:
        logger.error(f"Error cleaning old topics: {e}")


def generate_daily_summary(target_date: Optional[datetime] = None):
    """Generates and sends a daily CTI summary report for the specified date."""
    logger.info("Starting daily CTI summary generation...")

    if target_date is None:
        target_date = datetime.now() - timedelta(days=1)
    
    day_start = target_date.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = target_date.replace(hour=23, minute=59, second=59, microsecond=999999)
    date_str = target_date.strftime('%Y-%m-%d')

    logger.info(f"Generating summary for: {date_str} 00:00 to {date_str} 23:59")

    # Get all unsummarized topics created during the target day
    try:
        topics = db.get_unsummarized_topics_for_date(date_str)
    except Exception as e:
        logger.error(f"Error retrieving unsummarized topics for {date_str}: {e}")
        return None

    if not topics:
        logger.info(f"No unsummarized topics found for {date_str}")
        return None

    logger.info(f"Processing {len(topics)} unsummarized topics from {date_str}")

    # Build context for summary
    super_prompt = "=== SECTION 1: DAILY EVENTS (GROUPED BY TOPIC) ===\n"

    for i, topic in enumerate(topics, 1):
        super_prompt += f"\n📁 TOPIC #{i}: {topic['main_title']}\n"
        super_prompt += f"Articles in this topic: {topic['article_count']}\n"

        # Get articles for this topic
        try:
            articles = db.get_topic_linked_articles(topic['id'])
            for art in articles[:5]:  # Limit to 5 per topic
                source = art.get('source', 'Unknown')
                content_preview = art.get('content', '')[:300]
                super_prompt += f"  - [{source}] {content_preview}\n"
        except Exception as e:
            logger.warning(f"Error fetching articles for topic {topic['id']}: {e}")

    # Add CISA context
    super_prompt += "\n=== SECTION 2: CISA REFERENCE (For Correlation) ===\n"
    super_prompt += fetch_cisa_context()

    system_instruction = """
You are a CISO and Senior CTI Analyst. Produce a high-quality end-of-day report based on Section 1.
The articles are already grouped by topic. Cross-reference information within each topic for a comprehensive analysis.
Use Section 2 (CISA) to identify critical vulnerabilities (mark as 🚨 if found in CISA list).

EXPECTED MARKDOWN FORMAT (follow EXACTLY):

# 🛑 DAILY CYBER THREAT INTELLIGENCE REPORT

## 🌐 PART 1: STRATEGIC SUMMARY
- **Executive Summary**: (Max 3 sentences)
- **Major Trends**: (Key findings from grouped topics)

## 🛠️ PART 2: CRITICAL TECHNICAL ALERTS
- **Vulnerabilities**: (Critical CVEs and urgent items)
  - CVE-XXXX-XXXX: description
  - CVE-XXXX-XXXX: description
- **TTPs**: (Attack methods and techniques)
  - Technique name: details
    - Sub-details if needed
- **IOCs**: (Indicators of Compromise)
  - IP addresses, domains, hashes

## 📊 PART 3: RECOMMENDATIONS
- **Immediate Actions**: (What to do now)
  - Action 1
  - Action 2
- **Monitoring Focus**: (What to watch for)
  - Item 1
  - Item 2

STRICT FORMATTING RULES:
- Use EXACTLY 2 spaces for each level of list indentation
- Nested sub-items MUST be indented with 2 more spaces than their parent
- NEVER use tabs — only spaces for indentation
- Bold text uses **text** format (not __text__)
- Each section header (##) must be followed by a blank line before the list
- Keep list items concise — use sub-items for details, not long paragraphs
"""

    logger.info(f"Generating summary for {len(topics)} topics with AI provider...")

    try:
        ai_client = get_ai_client_for_role("analysis")
        summary_text = ai_client.generate_content(
            prompt=super_prompt,
            system_instruction=system_instruction,
            temperature=0.1,
            timeout=120
        )

        # Normalize markdown: ensure consistent 2-space list indentation
        summary_text = _normalize_markdown(summary_text)

        # Display summary
        logger.info("\n" + "=" * 70)
        logger.info(summary_text)
        logger.info("=" * 70)

        # Send to Teams if webhook configured
        if Config.TEAMS_WEBHOOK_URL:
            logger.info("Sending summary to Teams...")
            send_teams_notification(summary_text)

        # Archive locally
        archive_report_locally(summary_text)

        # Cache for web interface (keyed by the covered date)
        cache_synthesis_report(summary_text, topics, date_str, report_date=date_str)

        # Mark processed topics as summarized
        topic_ids_processed = [t['id'] for t in topics]
        db.mark_topics_as_summarized(topic_ids_processed)

        # Clean old data
        topic_retention_hours = int(os.getenv("TOPIC_RETENTION_HOURS", "168"))  # 7 days default
        clean_old_topics(hours_limit=topic_retention_hours)

        logger.info("✅ Daily summary completed successfully")
        return summary_text

    except Exception as e:
        logger.error(f"Summary generation failed: {e}")
        return None


def retry_failed_daily_summary(lookback_days: int = 3):
    """
    Retries daily summary generation for recent days where it might have failed.
    Checks for missing summary files and attempts to re-generate them.
    """
    logger.info(f"Checking for failed daily summaries for the last {lookback_days} days...")
    today = datetime.now()
    for i in range(1, lookback_days + 1):
        target_date = today - timedelta(days=i)
        date_str = target_date.strftime("%Y-%m-%d")
        report_file = f"reports/summary_{date_str}.md"

        if not os.path.exists(report_file):
            logger.warning(f"Summary report for {date_str} is missing. Attempting re-generation...")
            generate_daily_summary(target_date=target_date)
        else:
            logger.debug(f"Summary report for {date_str} already exists.")

    logger.info("Finished checking for failed daily summaries.")


def main():
    """Main entry point for daily summary generation."""
    generate_daily_summary() # Generate for yesterday (default)
    retry_failed_daily_summary() # Retry any failed summaries from recent days


if __name__ == "__main__":
    import logging
    main()
