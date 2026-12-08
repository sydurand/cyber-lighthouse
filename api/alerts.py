"""Alert-related API routes."""
from typing import Optional
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from fastapi import APIRouter, Query, HTTPException
import hashlib

from database import Database
from cache import get_cache
from logging_config import logger
from utils import (
    get_trending_tags,
    get_article_tags_with_fallback,
)
from export_utils import detect_severity_with_ai
from config import Config
from .models import (
    AlertsListResponse,
    AlertResponse,
    FilterStats,
)

router = APIRouter(prefix="/api", tags=["alerts"])

db = Database()
cache = get_cache()


def _seven_days_ago_cutoff() -> str:
    """Return date string 7 days ago in YYYY-MM-DD format."""
    return (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")


def _get_trending_topic_map():
    """
    Build a mapping of article_id -> topic_id for topics that meet
    the trending threshold (article_count >= TRENDING_TOPIC_MIN_ARTICLES)
    AND have at least one recent article within TOPIC_RETENTION_HOURS.
    
    Also returns topic_id -> latest_article_date for sort override
    and topic_id -> list of related article source info.
    """
    retention_hours = int(Config.TOPIC_RETENTION_HOURS)
    min_articles = Config.TRENDING_TOPIC_MIN_ARTICLES
    
    trending_articles, topic_latest_dates, topic_articles = \
        db.get_trending_topic_map_data(retention_hours, min_articles)
    
    return trending_articles, topic_latest_dates, topic_articles


@router.get("/alerts", response_model=AlertsListResponse)
def get_alerts(
    limit: int = Query(20, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    deduplicate: bool = Query(False, description="Deduplicate similar alerts using AI"),
    date_from: Optional[str] = Query(None, description="Start date (YYYY-MM-DD)"),
    date_to: Optional[str] = Query(None, description="End date (YYYY-MM-DD)"),
    severity: Optional[str] = Query(None, description="critical, high, medium or low"),
    search: Optional[str] = Query(None, description="Substring in title, analysis or content"),
    source: Optional[str] = Query(None, description="Comma-separated list of sources"),
    tag: Optional[str] = Query(None, description="Substring matched against article tags"),
) -> AlertsListResponse:
    """
    Get latest articles (real-time alerts), filtered and paginated in SQL.

    Articles in trending topics (multiple articles on same topic) are sorted
    by the topic's latest article date and tagged with #Trending.

    Filters, the trending ordering and the page window are all applied by the
    database in a single pass: total_count is the real number of matching alerts
    (it used to be the length of the current page) and page 2 returns the next
    alerts instead of nothing (the query used to be paginated in SQL and then
    sliced a second time in Python).

    Args:
        limit: Number of alerts to return (max 10000)
        offset: Number of alerts to skip
        deduplicate: If True, use AI to identify and deduplicate similar alerts
        date_from: Start date filter (YYYY-MM-DD)
        date_to: End date filter (YYYY-MM-DD)
        severity: Keep only this severity (critical/high/medium/low)
        search: Case-insensitive substring on title, analysis or content
        source: Comma-separated list of sources to keep
        tag: Substring matched against the article tags

    Returns:
        List of recent articles with their analysis and tags
    """
    try:
        sources = [s.strip() for s in source.split(",") if s.strip()] if source else None
        retention_hours = int(Config.TOPIC_RETENTION_HOURS)
        min_articles = Config.TRENDING_TOPIC_MIN_ARTICLES

        articles, total_count = db.get_articles(
            date_from=date_from,
            date_to=date_to,
            search=search,
            sources=sources,
            tag=tag,
            severity=severity,
            limit=limit,
            offset=offset,
            trending_recent_hours=retention_hours,
            trending_min_articles=min_articles,
        )

        # Trending topic map: gives the #Trending marker and related sources
        # (the ordering itself is done by SQL, see get_articles above)
        trending_articles, _, topic_articles = _get_trending_topic_map()

        all_alerts = []
        filtered_count = 0
        for article in articles:
            title = article.get("title", "")
            content = article.get("content", "")

            display_analysis = article.get("analysis", "")
            if not display_analysis:
                display_analysis = cache.get_analysis(title, content)

            if not display_analysis:
                display_analysis = f"[Pending analysis - {len(content)} chars of content available]"

            article_id = article.get("id", 0)
            tags = get_article_tags_with_fallback(article_id, title, display_analysis, content, db=db)
            
            # Add #Trending tag for articles in multi-article topics
            topic_id = trending_articles.get(article_id)
            if topic_id and "#Trending" not in tags:
                tags.append("#Trending")
                db.set_article_tags(article_id, tags)

            # Include related sources from the same topic
            topic_sources = []
            if topic_id:
                topic_sources = [
                    s for s in topic_articles.get(topic_id, [])
                    if s["id"] != article_id
                ]

            # Severity is stored with the analysis; derive and persist it for the
            # legacy rows that predate the column so filters stop missing them.
            alert_severity = article.get("severity")
            if not alert_severity:
                alert_severity = detect_severity_with_ai(display_analysis or "", title, tags)
                if article.get("analysis"):
                    db.set_article_severity(article_id, alert_severity)

            alert = AlertResponse(
                id=article.get("id", 0),
                source=article.get("source", "Unknown"),
                title=title,
                link=article.get("link", ""),
                date=article.get("date", ""),
                analysis=display_analysis,
                tags=tags,
                severity=alert_severity,
                topic_sources=topic_sources,
            )
            all_alerts.append(alert)

        dedup_count = 0
        if deduplicate and len(all_alerts) > 1:
            from utils import deduplicate_alerts_with_ai
            alerts_dict = [
                {
                    "id": a.id,
                    "title": a.title,
                    "analysis": a.analysis,
                    "source": a.source,
                    "date": a.date,
                    "link": a.link,
                    "tags": a.tags,
                }
                for a in all_alerts
            ]
            dedup_result = deduplicate_alerts_with_ai(alerts_dict)
            primary_alert_ids = set(dedup_result["groups"].values())
            dedup_count = len(all_alerts) - len(primary_alert_ids)
            all_alerts = [a for a in all_alerts if a.id in primary_alert_ids]
            if dedup_count:
                total_count = max(total_count - dedup_count, len(all_alerts))

        # Trending tags and severity badges describe the whole filtered window,
        # not the current page, so the numbers stay stable while paging and stay
        # meaningful when a severity filter is already applied.
        trending_tags = get_trending_tags(
            db.get_recent_article_tags(date_from=_seven_days_ago_cutoff())
        )
        severity_counts = db.get_severity_counts(
            date_from=date_from,
            date_to=date_to,
            search=search,
            sources=sources,
            tag=tag,
        )

        filter_stats = FilterStats(
            total_articles_in_db=db.count_articles(date_from=date_from, date_to=date_to),
            articles_after_filter=total_count + dedup_count,
            filtered_out=filtered_count,
            articles_after_dedup=len(all_alerts),
            duplicates_grouped=dedup_count,
            trending_tags=trending_tags,
            severity_counts=severity_counts,
        )

        return AlertsListResponse(
            alerts=all_alerts,
            total_count=total_count,
            limit=limit,
            offset=offset,
            filter_stats=filter_stats,
        )

    except Exception as e:
        logger.error(f"Error in get_alerts: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


@router.get("/alerts/{alert_id}", response_model=AlertResponse)
def get_alert(alert_id: int) -> AlertResponse:
    """Get a single alert by ID, with the related sources of its trending topic
    so the dashboard detail panel needs one request instead of two."""
    try:
        articles, _ = db.get_articles(article_id=alert_id)
        article = articles[0] if articles else None

        if not article:
            raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found")

        title = article.get("title", "")
        content = article.get("content", "")
        display_analysis = article.get("analysis") or cache.get_analysis(title, content)

        if not display_analysis:
            display_analysis = f"[Pending analysis - {len(content)} chars of content available]"

        tags = get_article_tags_with_fallback(article.get("id", 0), title, display_analysis, content, db=db)

        alert_severity = article.get("severity")
        if not alert_severity:
            alert_severity = detect_severity_with_ai(display_analysis or "", title, tags)
            if article.get("analysis"):
                db.set_article_severity(article.get("id", 0), alert_severity)

        topic_sources = db.get_topic_siblings(
            article.get("id", 0),
            min_articles=Config.TRENDING_TOPIC_MIN_ARTICLES,
            retention_hours=int(Config.TOPIC_RETENTION_HOURS),
        )

        return AlertResponse(
            id=article.get("id", 0),
            source=article.get("source", "Unknown"),
            title=title,
            link=article.get("link", ""),
            date=article.get("date", ""),
            analysis=display_analysis,
            tags=tags,
            severity=alert_severity,
            topic_sources=topic_sources,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching alert {alert_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


@router.post("/alerts/{alert_id}/reanalyze")
async def reanalyze_alert(alert_id: int) -> dict:
    """
    Re-analyze an alert with AI, overriding cached analysis.

    Useful when:
    - Initial analysis failed (AI service down)
    - Analysis quality was poor
    - Tags/severity need refresh

    Returns the new analysis and updated metadata.
    """
    try:
        from real_time import analyze_article_with_ai
        from optimization import get_call_counter
        from cache import get_cache

        # Get cache instance and clear any cached error state
        cache = get_cache()

        # Get article from database (targeted query instead of loading all)
        articles, _ = db.get_articles(article_id=alert_id)
        article = articles[0] if articles else None

        if not article:
            raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found")

        title = article.get("title", "")
        content = article.get("content", "")

        if not content or len(content) < 50:
            raise HTTPException(
                status_code=400,
                detail="Article content too short for meaningful analysis"
            )

        # Check rate limit
        call_counter = get_call_counter()
        if not call_counter.can_make_call():
            raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded. Please wait before re-analyzing."
            )

        logger.info(f"Manual re-analysis requested for alert {alert_id}: {title[:50]}...")

        # Clear any cached error state for this article
        cache_key = cache._hash_content(title, content)
        if cache_key in cache.cache:
            del cache.cache[cache_key]
            cache._save_cache()
            logger.debug(f"Cleared cache for article: {title[:50]}...")

        # Run blocking AI analysis in thread pool to avoid blocking the event loop
        import asyncio
        loop = asyncio.get_running_loop()
        executor = ThreadPoolExecutor(max_workers=1)
        new_analysis = await loop.run_in_executor(
            executor,
            lambda: analyze_article_with_ai(title, content, force_refresh=True)
        )
        executor.shutdown(wait=False)

        # Check if analysis actually succeeded
        if not new_analysis or new_analysis.startswith("⏳") or new_analysis.startswith("Analysis unavailable"):
            raise HTTPException(
                status_code=502,
                detail="AI analysis failed — service may be unavailable or rate limited. Check logs for details."
            )

        # Update analysis in database
        success = db.set_article_analysis(article.get("link", ""), new_analysis)
        if not success:
            logger.warning(f"Failed to update analysis in DB for alert {alert_id}, trying by ID...")
            # Fallback: update by article ID through the Database layer
            # (raw sqlite3.connect bypassed PRAGMs/connection lifecycle)
            if not db.set_article_analysis_by_id(alert_id, new_analysis):
                logger.error(f"Failed to update analysis by ID for alert {alert_id}")
                raise HTTPException(
                    status_code=500,
                    detail="Analysis succeeded but failed to update database"
                )

        # Clear tag cache to force re-extraction with new analysis
        tags_cache_key = hashlib.sha256(f"tags:{title}".encode()).hexdigest()
        from utils import _tag_cache # Keep this import for cache interaction
        if tags_cache_key in _tag_cache:
            del _tag_cache[tags_cache_key]

        # Extract new tags using the centralized function
        content = article.get("content", "")
        new_tags = get_article_tags_with_fallback(alert_id, title, new_analysis, content, use_ai=True, db=db)

        # Calculate new severity
        new_severity = detect_severity_with_ai(new_analysis, title, new_tags or [])

        logger.info(
            f"Re-analysis complete for alert {alert_id}: "
            f"severity={new_severity}, tags={len(new_tags or [])}"
        )

        return {
            "message": "Analysis refreshed successfully",
            "analysis": new_analysis,
            "severity": new_severity,
            "tags": new_tags or [],
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error re-analyzing alert {alert_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")
