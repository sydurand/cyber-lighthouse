"""Database abstraction layer for Cyber-Lighthouse."""
import sqlite3
import json
import hashlib
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional
from config import Config
from logging_config import logger


def _is_duplicate_column_error(error: Exception) -> bool:
    """True if the SQLite error is the benign 'duplicate column name' case."""
    return "duplicate column name" in str(error).lower()


def _like_pattern(value: str) -> str:
    """Wrap user input for a LIKE comparison, escaping the SQL wildcards so a
    searched '%' or '_' matches literally instead of broadening the filter."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class AnalysisRetryPolicy:
    """Single definition of the background analysis-retry rules.

    Articles whose AI analysis failed are retried by the scheduler's recovery
    loop (real_time.reprocess_failed_analyses). The delay grows quadratically
    per attempt and is capped, and only after MAX_RETRIES is a row considered
    unrecoverable — the previous ceiling of 5 meant a single AI outage during an
    article's window abandoned it permanently.

    Keep get_articles_needing_analysis and the pending/stalled counters reading
    these values instead of hardcoding them again.
    """

    MAX_RETRIES = 60
    BACKOFF_SECONDS = 300            # 5 minutes base
    MAX_DELAY_SECONDS = 12 * 3600    # never wait longer than half a day
    BATCH_LIMIT = 10                 # analyses per cycle, to respect the quota


class Database:
    """SQLite database manager for articles."""

    def __init__(self, db_file: str = None):
        """Initialize database connection."""
        import os
        raw_path = db_file or Config.DATABASE_FILE
        # Make relative paths absolute to avoid thread working directory issues
        if not os.path.isabs(raw_path):
            self.db_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), raw_path)
        else:
            self.db_file = raw_path
        self._init_database()

    # Schema/migrations are idempotent but not free: remember which files were
    # already initialized in this process (Database() was previously
    # re-instantiated on every call, re-running all migrations each time).
    _initialized_files: set = set()
    _init_lock = threading.Lock()

    def _already_initialized(self) -> bool:
        return self.db_file in Database._initialized_files and Path(self.db_file).exists()

    @contextmanager
    def _get_connection(self):
        """
        Thread-safe SQLite connection with WAL mode configured.

        Context manager that commits on success, rolls back on error,
        and ALWAYS closes the connection (unlike `with sqlite3.connect(...)`,
        which only manages the transaction and leaks the connection).
        """
        conn = sqlite3.connect(self.db_file)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=10000")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        finally:
            conn.close()

    def _init_database(self):
        """Create database schema if it doesn't exist."""
        if self._already_initialized():
            return
        with Database._init_lock:
            if self._already_initialized():
                return
            self._init_database_schema()
            Database._initialized_files.add(self.db_file)

    def _init_database_schema(self):
        """Run the actual schema creation/migration statements."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS articles (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        source TEXT NOT NULL,
                        title TEXT NOT NULL,
                        content TEXT,
                        link TEXT UNIQUE NOT NULL,
                        content_hash TEXT,
                        analysis TEXT,
                        tags_json TEXT,
                        date TEXT NOT NULL,
                        processed_for_daily BOOLEAN DEFAULT 0,
                        analysis_retry_count INTEGER DEFAULT 0,
                        last_analysis_attempt TIMESTAMP,
                        severity TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_link ON articles(link)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_date ON articles(date)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_source ON articles(source)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_processed ON articles(processed_for_daily)")

                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS topics (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        main_title TEXT NOT NULL,
                        embedding BLOB,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        processed_for_summary BOOLEAN DEFAULT 0,
                        rapid_alert_sent BOOLEAN DEFAULT 0,
                        latest_article_date TEXT
                    )
                """)
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_topics_created_at ON topics(created_at)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_topics_processed_for_summary ON topics(processed_for_summary)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_topics_latest_article_date ON topics(latest_article_date)")

                # Migration: Add tags_json column if it doesn't exist
                try:
                    cursor.execute("ALTER TABLE articles ADD COLUMN tags_json TEXT")
                    logger.info("Migration: Added tags_json column to articles table")
                except sqlite3.OperationalError as e:
                    if not _is_duplicate_column_error(e):
                        logger.error(f"Migration failed: {e}")

                # Migration: Add analysis_retry_count column if it doesn't exist
                try:
                    cursor.execute("ALTER TABLE articles ADD COLUMN analysis_retry_count INTEGER DEFAULT 0")
                    logger.info("Migration: Added analysis_retry_count column to articles table")
                except sqlite3.OperationalError as e:
                    if not _is_duplicate_column_error(e):
                        logger.error(f"Migration failed: {e}")

                # Migration: Add last_analysis_attempt column if it doesn't exist
                try:
                    cursor.execute("ALTER TABLE articles ADD COLUMN last_analysis_attempt TIMESTAMP")
                    logger.info("Migration: Added last_analysis_attempt column to articles table")
                except sqlite3.OperationalError as e:
                    if not _is_duplicate_column_error(e):
                        logger.error(f"Migration failed: {e}")

                # Migration: Add severity column if it doesn't exist.
                # Severity used to be recomputed from the analysis text on every
                # API request, so it could not be filtered or paginated in SQL.
                try:
                    cursor.execute("ALTER TABLE articles ADD COLUMN severity TEXT")
                    logger.info("Migration: Added severity column to articles table")
                except sqlite3.OperationalError as e:
                    if not _is_duplicate_column_error(e):
                        logger.error(f"Migration failed: {e}")
                try:
                    cursor.execute("CREATE INDEX IF NOT EXISTS idx_articles_severity ON articles(severity)")
                except sqlite3.OperationalError as e:
                    logger.error(f"Index creation failed: {e}")
                
                # Migration: Add rapid_alert_sent column to topics table
                try:
                    cursor.execute("ALTER TABLE topics ADD COLUMN rapid_alert_sent BOOLEAN DEFAULT 0")
                    logger.info("Migration: Added rapid_alert_sent column to topics table")
                except sqlite3.OperationalError as e:
                    if not _is_duplicate_column_error(e):
                        logger.error(f"Migration failed: {e}")

                # Migration: Add embedding column if it doesn't exist (for existing databases)
                try:
                    cursor.execute("ALTER TABLE topics ADD COLUMN embedding BLOB")
                    logger.info("Migration: Added embedding column to topics table")
                except sqlite3.OperationalError as e:
                    if not _is_duplicate_column_error(e):
                        logger.error(f"Migration failed: {e}")

                # Migration: Add latest_article_date column for proper topic timeline ordering
                try:
                    cursor.execute("ALTER TABLE topics ADD COLUMN latest_article_date TEXT")
                    logger.info("Migration: Added latest_article_date column to topics table")
                except sqlite3.OperationalError as e:
                    if not _is_duplicate_column_error(e):
                        logger.error(f"Migration failed: {e}")

                # Article-Topic mapping table
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS article_topics (
                        article_id INTEGER NOT NULL,
                        topic_id INTEGER NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (article_id, topic_id),
                        FOREIGN KEY (article_id) REFERENCES articles(id) ON DELETE CASCADE,
                        FOREIGN KEY (topic_id) REFERENCES topics(id) ON DELETE CASCADE
                    )
                """)
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_article_topic ON article_topics(topic_id)")

                # Backfill latest_article_date AFTER article_topics exists (was previously
                # inside the ALTER migration, where "no such table" silently skipped it)
                try:
                    cursor.execute("""
                        UPDATE topics
                        SET latest_article_date = (
                            SELECT MAX(a.date)
                            FROM articles a
                            JOIN article_topics at ON a.id = at.article_id
                            WHERE at.topic_id = topics.id
                        )
                        WHERE latest_article_date IS NULL
                    """)
                    if cursor.rowcount > 0:
                        logger.info(f"Migration: Backfilled latest_article_date for {cursor.rowcount} topic(s)")
                except sqlite3.OperationalError as e:
                    logger.error(f"Migration backfill failed: {e}")

                # Legacy rows: the alerts API used to write its own "[Pending
                # analysis - N chars of content available]" text into the analysis
                # column. That is not an analysis — it blocked re-queueing (the row
                # looked non-empty), produced junk severity and polluted tags.
                # Clear it so those articles are analysed for real; their severity
                # goes back to NULL until a real analysis lands.
                try:
                    cursor.execute("""
                        UPDATE articles
                        SET analysis = NULL, severity = NULL,
                            analysis_retry_count = 0, last_analysis_attempt = NULL
                        WHERE analysis LIKE '[Pending analysis%'
                    """)
                    if cursor.rowcount > 0:
                        logger.info(
                            f"Migration: cleared {cursor.rowcount} fabricated analysis row(s) for re-analysis"
                        )
                except sqlite3.OperationalError as e:
                    logger.error(f"Migration cleanup failed: {e}")

                # Backfill severity for articles analysed before the column existed.
                # detect_severity_with_ai() is pure text parsing (no AI/network call),
                # so a single pass is cheap. Idempotent: it only touches rows where the
                # column is still NULL; unanalysed rows are filled lazily at write time.
                try:
                    self._backfill_missing_severity(cursor)
                except Exception as e:
                    logger.warning(f"Severity backfill skipped: {e}")

                # Suggested tags table (AI-detected emerging tags)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS suggested_tags (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        tag TEXT NOT NULL UNIQUE,
                        category TEXT,
                        first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        article_count INTEGER DEFAULT 1,
                        article_ids TEXT,
                        sample_articles TEXT,
                        status TEXT DEFAULT 'pending',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_suggested_status ON suggested_tags(status)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_suggested_tag ON suggested_tags(tag)")

                # Settings table for application configuration
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        category TEXT DEFAULT 'general',
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_settings_category ON settings(category)")

                # Migration: Seed default RSS feeds if settings table is empty
                try:
                    cursor.execute("SELECT COUNT(*) as cnt FROM settings")
                    if cursor.fetchone()[0] == 0:
                        from pathlib import Path as PathLib
                        feeds_file = PathLib(__file__).parent / "rss_feeds.json"
                        if feeds_file.exists():
                            with open(feeds_file, "r") as f:
                                feeds_data = json.load(f)
                            cursor.execute(
                                "INSERT INTO settings (key, value, category) VALUES (?, ?, ?)",
                                ("rss_feeds", json.dumps(feeds_data.get("feeds", [])), "feeds")
                            )
                            logger.info("Migration: Seeded RSS feeds from rss_feeds.json into settings table")
                        else:
                            # Fallback feeds
                            fallback = [
                                {"name": "BleepingComputer", "url": "https://www.bleepingcomputer.com/feed/", "enabled": True},
                                {"name": "SANS_ISC", "url": "https://isc.sans.edu/rssfeed_full.xml", "enabled": True},
                                {"name": "DarkReading", "url": "https://www.darkreading.com/rss.xml", "enabled": True},
                            ]
                            cursor.execute(
                                "INSERT INTO settings (key, value, category) VALUES (?, ?, ?)",
                                ("rss_feeds", json.dumps(fallback), "feeds")
                            )
                            logger.info("Migration: Seeded default RSS feeds into settings table")
                except Exception as e:
                    logger.warning(f"Migration seeding warning: {e}")

                # Users table (dashboard authentication)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username TEXT NOT NULL UNIQUE,
                        email TEXT,
                        display_name TEXT,
                        password_hash TEXT NOT NULL,
                        role TEXT NOT NULL DEFAULT 'user',
                        is_active BOOLEAN NOT NULL DEFAULT 1,
                        must_change_password BOOLEAN NOT NULL DEFAULT 0,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        last_login TIMESTAMP
                    )
                """)
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)")

                # Sessions table (HttpOnly auth cookies; only the token HASH is stored)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS sessions (
                        token_hash TEXT PRIMARY KEY,
                        user_id INTEGER NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        expires_at TIMESTAMP NOT NULL
                    )
                """)
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at)")

                # API keys table (machine access, admin-managed; only the key HASH is stored)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS api_keys (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        key_hash TEXT NOT NULL UNIQUE,
                        key_prefix TEXT NOT NULL,
                        role TEXT NOT NULL DEFAULT 'user',
                        created_by INTEGER,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        last_used_at TIMESTAMP,
                        expires_at TIMESTAMP,
                        is_active BOOLEAN NOT NULL DEFAULT 1
                    )
                """)
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_api_keys_prefix ON api_keys(key_prefix)")

                conn.commit()
            logger.debug(f"Database initialized: {self.db_file}")
        except sqlite3.Error as e:
            logger.error(f"Database initialization error: {e}")
            raise

    def add_article(self, source: str, title: str, content: str, link: str, date: str = None) -> bool:
        """
        Add an article to the database.

        Returns:
            True if added, False if article already exists (duplicate link)
        """
        if date is None:
            date = datetime.now().strftime("%Y-%m-%d")

        content_hash = self._hash_content(content) if content else None

        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO articles (source, title, content, link, content_hash, date)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (source, title, content, link, content_hash, date))
                conn.commit()
            logger.debug(f"Article added: {title[:50]}...")
            return True
        except sqlite3.IntegrityError:
            logger.debug(f"Article already exists: {link}")
            return False
        except sqlite3.Error as e:
            logger.error(f"Error adding article: {e}")
            return False

    @staticmethod
    def _sync_severity(cursor, article_id: int = None, link: str = None) -> None:
        """Recompute and store an article's severity from its analysis.

        detect_severity_with_ai() is pure text parsing (no AI/network call), so
        deriving the column here is cheap and keeps it consistent with both the
        analysis and the tags, which is what the alert list filters and sorts on.
        """
        from export_utils import detect_severity_with_ai

        if article_id is not None:
            row = cursor.execute(
                "SELECT id, title, analysis, tags_json FROM articles WHERE id = ?",
                (article_id,),
            ).fetchone()
        else:
            row = cursor.execute(
                "SELECT id, title, analysis, tags_json FROM articles WHERE link = ?",
                (link,),
            ).fetchone()
        if row is None:
            return

        analysis = row[2] or ""
        if not analysis:
            return  # nothing to derive from: stays NULL until the analysis lands

        try:
            tags = json.loads(row[3]) if row[3] else []
        except (TypeError, ValueError):
            tags = []
        if not isinstance(tags, list):
            tags = []

        severity = detect_severity_with_ai(analysis, row[1] or "", tags)
        cursor.execute("UPDATE articles SET severity = ? WHERE id = ?", (severity, row[0]))

    def _backfill_missing_severity(self, cursor, batch_size: int = 500,
                                  max_rows: int = 20000) -> int:
        """Fill the severity column for articles analysed before it existed.

        Only touches rows still NULL, so it is idempotent and costs nothing once
        the migration has run. Articles with no analysis stay NULL by design.
        """
        from export_utils import detect_severity_with_ai

        rows = cursor.execute(
            """SELECT id, title, analysis, tags_json FROM articles
               WHERE severity IS NULL AND analysis IS NOT NULL AND analysis != ''
               ORDER BY id DESC LIMIT ?""",
            (max_rows,),
        ).fetchall()
        if not rows:
            return 0

        updates = []
        for row in rows:
            try:
                tags = json.loads(row[3]) if row[3] else []
            except (TypeError, ValueError):
                tags = []
            if not isinstance(tags, list):
                tags = []
            severity = detect_severity_with_ai(row[2] or "", row[1] or "", tags)
            updates.append((severity, row[0]))

        for start in range(0, len(updates), batch_size):
            cursor.executemany(
                "UPDATE articles SET severity = ? WHERE id = ?",
                updates[start:start + batch_size],
            )

        logger.info(f"Migration: Backfilled severity for {len(updates)} article(s)")
        return len(updates)

    def set_article_analysis(self, link: str, analysis: str) -> bool:
        """
        Update the analysis for an article by link.

        Args:
            link: Article link
            analysis: Analysis text to store

        Returns:
            True if updated, False otherwise
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE articles
                    SET analysis = ?,
                        analysis_retry_count = 0,
                        last_analysis_attempt = CURRENT_TIMESTAMP
                    WHERE link = ?
                """, (analysis, link))
                updated = cursor.rowcount
                if updated:
                    self._sync_severity(cursor, link=link)
                conn.commit()
            success = updated > 0
            if success:
                logger.debug(f"Analysis stored for article: {link[:60]}...")
            return success
        except sqlite3.Error as e:
            logger.error(f"Error setting article analysis: {e}")
            return False

    def set_article_tags(self, article_id: int, tags: list) -> bool:
        """
        Save tags to an article's tags_json column.

        Args:
            article_id: Article ID
            tags: List of tag strings

        Returns:
            True if updated
        """
        import json
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE articles
                    SET tags_json = ?
                    WHERE id = ?
                """, (json.dumps(tags), article_id))
                updated = cursor.rowcount
                if updated:
                    # Severity keywords can come from the tags too
                    self._sync_severity(cursor, article_id=article_id)
                conn.commit()
                return updated > 0
        except sqlite3.Error as e:
            logger.error(f"Error setting article tags: {e}")
            return False

    def get_article_tags(self, article_id: int) -> list:
        """
        Get tags for an article from the database.

        Args:
            article_id: Article ID

        Returns:
            List of tags, or empty list if not set
        """
        import json
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT tags_json FROM articles WHERE id = ?", (article_id,))
                row = cursor.fetchone()
                if row and row[0]:
                    return json.loads(row[0])
                return []
        except (sqlite3.Error, json.JSONDecodeError) as e:
            logger.error(f"Error getting article tags: {e}")
            return []

    def add_tag_to_articles(self, article_ids: list, tag: str) -> int:
        """
        Add a tag to multiple articles (merges with existing tags).

        Args:
            article_ids: List of article IDs
            tag: Tag to add

        Returns:
            Number of articles updated
        """
        import json
        updated = 0
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                for article_id in article_ids:
                    # Get existing tags
                    cursor.execute("SELECT tags_json FROM articles WHERE id = ?", (article_id,))
                    row = cursor.fetchone()
                    existing = json.loads(row[0]) if row and row[0] else []

                    # Add tag if not present
                    if tag not in existing:
                        existing.append(tag)
                        cursor.execute("""
                            UPDATE articles SET tags_json = ? WHERE id = ?
                        """, (json.dumps(existing), article_id))
                        updated += 1

                conn.commit()
                logger.info(f"Added tag '{tag}' to {updated} articles")
                return updated
        except (sqlite3.Error, json.JSONDecodeError) as e:
            logger.error(f"Error adding tag to articles: {e}")
            return updated

    def retroactive_tag_articles(self, tag: str, keywords: list) -> int:
        """
        Find all articles matching a tag's keywords and apply the tag.
        Searches both title and content columns.

        Args:
            tag: Tag to apply (e.g., "#Revil")
            keywords: List of keyword strings to match against

        Returns:
            Number of articles tagged
        """
        import json
        try:
            if not keywords:
                return 0
            with self._get_connection() as conn:
                cursor = conn.cursor()

                # Build OR query for all keywords against title and content.
                # Escape LIKE wildcards (% and _) so a keyword containing them
                # cannot match every row (e.g. AI-suggested tags with a '%').
                escaped = [kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                           for kw in keywords]
                conditions = []
                params = []
                for kw in escaped:
                    conditions.append("title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\'")
                    params.extend([f"%{kw}%", f"%{kw}%"])

                where_clause = " OR ".join(conditions)
                cursor.execute(f"""
                    SELECT id, tags_json FROM articles WHERE {where_clause}
                """, params)

                rows = cursor.fetchall()
                updated = 0
                for article_id, existing_tags_json in rows:
                    existing = json.loads(existing_tags_json) if existing_tags_json else []
                    if tag not in existing:
                        existing.append(tag)
                        cursor.execute(
                            "UPDATE articles SET tags_json = ? WHERE id = ?",
                            (json.dumps(existing), article_id)
                        )
                        updated += 1

                conn.commit()
                if updated:
                    logger.info(f"Retroactively tagged {updated} additional articles with {tag}")
                return updated
        except sqlite3.Error as e:
            logger.error(f"Error in retroactive tagging: {e}")
            return 0

    def get_unprocessed_articles(self) -> list:
        """Get all articles not yet processed for daily synthesis."""
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT * FROM articles
                    WHERE processed_for_daily = 0
                    ORDER BY created_at DESC
                """)
                articles = [dict(row) for row in cursor.fetchall()]
            logger.debug(f"Retrieved {len(articles)} unprocessed articles")
            return articles
        except sqlite3.Error as e:
            logger.error(f"Error retrieving unprocessed articles: {e}")
            return []

    def get_articles_needing_analysis(self, limit: int = AnalysisRetryPolicy.BATCH_LIMIT) -> list:
        """
        Get articles that are missing AI analysis, respecting retry counts and exponential backoff.

        Failed analyses keep being retried. The old ceiling of 5 attempts meant
        that an article which missed its window during an AI outage or a rate
        limit burst was abandoned permanently, and the dashboard showed a
        placeholder instead of a summary for the rest of its life. The delay
        still grows quadratically, capped at 12 hours, so the (much higher)
        ceiling only protects against a genuinely poisonous article burning
        quota on every cycle.

        Args:
            limit: Maximum number of articles to retrieve.

        Returns:
            List of article dicts ready for re-analysis.
        """
        MAX_ANALYSIS_RETRIES = AnalysisRetryPolicy.MAX_RETRIES
        ANALYSIS_RETRY_BACKOFF_SECONDS = AnalysisRetryPolicy.BACKOFF_SECONDS
        ANALYSIS_RETRY_MAX_DELAY_SECONDS = AnalysisRetryPolicy.MAX_DELAY_SECONDS

        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()

                # Atomic claim: take the write lock first, then select + mark the
                # rows in a single statement. Prevents two concurrent callers
                # (scheduler loop and manual endpoint) from claiming the same
                # articles and paying for duplicate AI analyses.
                cursor.execute("BEGIN IMMEDIATE")
                cursor.execute("""
                    UPDATE articles
                    SET analysis_retry_count = analysis_retry_count + 1,
                        last_analysis_attempt = CURRENT_TIMESTAMP
                    WHERE id IN (
                        SELECT id FROM articles
                        WHERE (analysis IS NULL OR analysis = '' OR analysis LIKE '[Pending%')
                          AND analysis_retry_count < ?
                          AND (
                                last_analysis_attempt IS NULL
                                OR
                                STRFTIME('%s', 'now') - STRFTIME('%s', last_analysis_attempt)
                                > MIN((analysis_retry_count * analysis_retry_count + 1) * ?, ?)
                              )
                        ORDER BY created_at DESC
                        LIMIT ?
                    )
                    RETURNING *
                """, (MAX_ANALYSIS_RETRIES, ANALYSIS_RETRY_BACKOFF_SECONDS,
                      ANALYSIS_RETRY_MAX_DELAY_SECONDS, limit))

                articles_to_retry = [dict(row) for row in cursor.fetchall()]
                conn.commit()

                if articles_to_retry:
                    logger.debug(f"Prepared {len(articles_to_retry)} articles for re-analysis, incremented retry count.")

                return articles_to_retry
        except sqlite3.Error as e:
            logger.error(f"Error retrieving articles needing analysis with retry logic: {e}")
            return []

    @staticmethod
    def _article_where(article_id: Optional[int] = None,
                       date_from: Optional[str] = None,
                       date_to: Optional[str] = None,
                       search: Optional[str] = None,
                       sources: Optional[list] = None,
                       tag: Optional[str] = None,
                       severity: Optional[str] = None,
                       alias: str = "a") -> tuple[str, list]:
        """Build the WHERE clause + bound parameters shared by every article
        query (list, severity counts, tag counts) so a filter can never mean two
        different things depending on the endpoint. Values are always bound,
        LIKE wildcards in user input are escaped."""
        q = f"{alias}." if alias else ""
        clauses = []
        params = []

        if article_id is not None:
            clauses.append(f"{q}id = ?")
            params.append(article_id)
        if date_from:
            clauses.append(f"{q}date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append(f"{q}date <= ?")
            params.append(date_to)
        if severity:
            clauses.append(f"{q}severity = ?")
            params.append(severity.strip().lower())
        if sources:
            wanted = [s for s in sources if s]
            if wanted:
                clauses.append(f"{q}source IN (" + ", ".join("?" * len(wanted)) + ")")
                params.extend(wanted)
        if search:
            pattern = _like_pattern(search.lower())
            clauses.append(
                f"(LOWER({q}title) LIKE ? ESCAPE '\\' "
                f"OR LOWER(COALESCE({q}analysis, '')) LIKE ? ESCAPE '\\' "
                f"OR LOWER(COALESCE({q}content, '')) LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern])
        if tag:
            clauses.append(f"LOWER(COALESCE({q}tags_json, '')) LIKE ? ESCAPE '\\'")
            params.append(_like_pattern(tag.lower()))

        where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
        return where_sql, params

    def get_articles(
        self,
        article_id: Optional[int] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        search: Optional[str] = None,
        sources: Optional[list] = None,
        tag: Optional[str] = None,
        severity: Optional[str] = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
        trending_recent_hours: Optional[int] = None,
        trending_min_articles: Optional[int] = None,
    ) -> tuple[list[dict], int]:
        """
        Get articles from the database with SQL-side filters and pagination.

        Args:
            article_id: Specific article ID to retrieve.
            date_from: Start date (YYYY-MM-DD) for filtering.
            date_to: End date (YYYY-MM-DD) for filtering.
            search: Case-insensitive substring on title, analysis or content.
            sources: Restrict to these sources (IN list).
            tag: Substring matched against the stored tags_json.
            severity: critical / high / medium / low.
            limit: Maximum number of articles to return.
            offset: Number of articles to skip.
            trending_recent_hours: Together with trending_min_articles, articles
                belonging to a trending topic are ordered by that topic's latest
                article date. This is the ordering the alert list has always used,
                applied in SQL so it holds across pages instead of per page.
            trending_min_articles: Minimum articles for a topic to be trending.

        Returns:
            (articles, total_count): total_count is the exact number of rows
            matching the filters, and limit/offset page over that same set —
            pagination is applied once, here, and the caller must not slice again.
        """
        from datetime import timedelta, timezone

        where_sql, filters = self._article_where(
            article_id=article_id, date_from=date_from, date_to=date_to,
            search=search, sources=sources, tag=tag, severity=severity,
        )

        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()

                # Exact count of the filtered set. No topic join: an article is
                # one row whatever topic it is clustered into.
                cursor.execute(f"SELECT COUNT(*) FROM articles a {where_sql}", filters)
                total_count = cursor.fetchone()[0]

                query_params = list(filters)
                if trending_recent_hours is not None and trending_min_articles is not None:
                    # articles.created_at is stored in UTC (CURRENT_TIMESTAMP)
                    limit_date = (datetime.now(timezone.utc)
                                  - timedelta(hours=trending_recent_hours)
                                  ).strftime("%Y-%m-%d %H:%M:%S")
                    article_query = f"""
                        WITH recent_topics AS (
                            SELECT at.topic_id AS topic_id
                            FROM article_topics at
                            JOIN articles art ON art.id = at.article_id
                            GROUP BY at.topic_id
                            HAVING COUNT(DISTINCT at.article_id) >= ?
                               AND MAX(art.created_at) >= ?
                        ),
                        topic_sort AS (
                            SELECT at.article_id AS article_id,
                                   MAX(t.latest_article_date) AS topic_latest
                            FROM article_topics at
                            JOIN topics t ON t.id = at.topic_id
                            JOIN recent_topics rt ON rt.topic_id = at.topic_id
                            GROUP BY at.article_id
                        )
                        SELECT a.* FROM articles a
                        LEFT JOIN topic_sort ts ON ts.article_id = a.id
                        {where_sql}
                        ORDER BY COALESCE(ts.topic_latest, a.date) DESC,
                                 a.date DESC, a.id DESC
                    """
                    query_params = [trending_min_articles, limit_date] + filters
                else:
                    article_query = (
                        f"SELECT a.* FROM articles a {where_sql} "
                        "ORDER BY a.created_at DESC, a.id DESC"
                    )

                if limit is not None:
                    article_query += " LIMIT ?"
                    query_params.append(limit)
                if offset is not None:
                    article_query += " OFFSET ?"
                    query_params.append(offset)

                cursor.execute(article_query, query_params)
                articles = [dict(row) for row in cursor.fetchall()]

            logger.debug(f"Retrieved {len(articles)} articles (total: {total_count}) with filters.")
            return articles, total_count
        except sqlite3.Error as e:
            logger.error(f"Error retrieving articles with filters: {e}")
            return [], 0

    def count_articles(self, date_from: Optional[str] = None,
                       date_to: Optional[str] = None,
                       search: Optional[str] = None,
                       sources: Optional[list] = None,
                       tag: Optional[str] = None,
                       severity: Optional[str] = None) -> int:
        """Number of articles matching the filters, without reading them."""
        where_sql, params = self._article_where(
            date_from=date_from, date_to=date_to, search=search,
            sources=sources, tag=tag, severity=severity,
        )
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(f"SELECT COUNT(*) FROM articles a {where_sql}", params)
                return cursor.fetchone()[0]
        except sqlite3.Error as e:
            logger.error(f"Error counting articles: {e}")
            return 0

    def get_topic_siblings(self, article_id: int, min_articles: int = 2,
                           retention_hours: int = 72) -> list:
        """Other articles sharing a trending topic with this one (detail panel),
        with the same trending rules as the list: enough articles in the topic
        and at least one recent one. Targeted query, unlike the full map."""
        from datetime import timedelta, timezone

        limit_date = (datetime.now(timezone.utc)
                      - timedelta(hours=retention_hours)).strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    """WITH my_topics AS (
                           SELECT topic_id FROM article_topics WHERE article_id = :aid
                       ),
                       qualified AS (
                           SELECT at.topic_id AS topic_id
                           FROM article_topics at
                           JOIN articles art ON art.id = at.article_id
                           WHERE at.topic_id IN (SELECT topic_id FROM my_topics)
                           GROUP BY at.topic_id
                           HAVING COUNT(DISTINCT at.article_id) >= :min_articles
                              AND MAX(art.created_at) >= :limit_date
                       )
                       SELECT a.id, a.source, a.title, a.link, a.date
                       FROM article_topics at
                       JOIN articles a ON a.id = at.article_id
                       WHERE at.topic_id IN (SELECT topic_id FROM qualified)
                         AND at.article_id != :aid
                       ORDER BY a.date DESC, a.id DESC""",
                    {"aid": article_id, "min_articles": min_articles, "limit_date": limit_date},
                )
                return [dict(row) for row in cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error fetching topic siblings for article {article_id}: {e}")
            return []

    def get_severity_counts(self, date_from: Optional[str] = None,
                            date_to: Optional[str] = None,
                            search: Optional[str] = None,
                            sources: Optional[list] = None,
                            tag: Optional[str] = None) -> dict:
        """Severity -> count, straight from SQL. Feeds the filter badges and the
        dashboard distribution without shipping articles to the browser. The
        counts honour every active filter except severity itself, so switching
        severity shows stable numbers instead of the current page's contents."""
        where_sql, params = self._article_where(
            date_from=date_from, date_to=date_to, search=search, sources=sources, tag=tag,
        )
        joiner = " AND " if where_sql else " WHERE "
        where_sql = f"{where_sql}{joiner}a.severity IS NOT NULL"
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"SELECT a.severity, COUNT(*) FROM articles a {where_sql} "
                    "GROUP BY a.severity",
                    params,
                )
                return {row[0]: row[1] for row in cursor.fetchall()}
        except sqlite3.Error as e:
            logger.error(f"Error counting severities: {e}")
            return {}

    def get_recent_article_tags(self, date_from: Optional[str] = None,
                                date_to: Optional[str] = None,
                                limit: int = 1000) -> list:
        """Stored tags of recent articles, read from tags_json only (no AI
        fallback), for the trending-tags widget over the whole window instead of
        over one page."""
        articles, _ = self.get_articles(date_from=date_from, date_to=date_to, limit=limit)
        result = []
        for article in articles:
            raw = article.get("tags_json")
            tags = []
            if raw:
                try:
                    tags = json.loads(raw)
                except (TypeError, ValueError):
                    tags = []
            if not isinstance(tags, list):
                tags = []
            result.append({"id": article.get("id"), "date": article.get("date", ""), "tags": tags})
        return result

    def set_article_severity(self, article_id: int, severity: str) -> bool:
        """Store a severity computed elsewhere (lazy fill for legacy rows)."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("UPDATE articles SET severity = ? WHERE id = ?",
                               ((severity or "").lower() or None, article_id))
                conn.commit()
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error setting severity for article {article_id}: {e}")
            return False

    def get_source_counts(self) -> dict:
        """Source -> article count (replaces the Python grouping over the whole table)."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT source, COUNT(*) FROM articles GROUP BY source "
                    "ORDER BY COUNT(*) DESC, source ASC"
                )
                return {row[0]: row[1] for row in cursor.fetchall()}
        except sqlite3.Error as e:
            logger.error(f"Error counting articles by source: {e}")
            return {}

    def get_daily_counts(self, max_days: int = 120) -> dict:
        """Date -> article count, most recent `max_days` publication dates only."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT date, COUNT(*) FROM articles GROUP BY date "
                    "ORDER BY date DESC LIMIT ?",
                    (max_days,),
                )
                rows = cursor.fetchall()
            return {row[0]: row[1] for row in reversed(rows)}
        except sqlite3.Error as e:
            logger.error(f"Error counting articles by date: {e}")
            return {}

    def get_article_totals(self, today: Optional[str] = None,
                           week_start: Optional[str] = None) -> dict:
        """Headline counters in a single pass: total, today, week, processed.
        Also carries the critical/high counts the dashboard KPI row needs."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT COUNT(*),
                              SUM(CASE WHEN date = ? THEN 1 ELSE 0 END),
                              SUM(CASE WHEN date >= ? THEN 1 ELSE 0 END),
                              SUM(CASE WHEN processed_for_daily = 0 THEN 1 ELSE 0 END),
                              SUM(CASE WHEN severity = 'critical' THEN 1 ELSE 0 END),
                              SUM(CASE WHEN severity = 'high' THEN 1 ELSE 0 END),
                              SUM(CASE WHEN analysis IS NULL OR TRIM(analysis) = ''
                                         OR analysis LIKE '[Pending%' THEN 1 ELSE 0 END),
                              SUM(CASE WHEN (analysis IS NULL OR TRIM(analysis) = ''
                                              OR analysis LIKE '[Pending%')
                                        AND analysis_retry_count >= ? THEN 1 ELSE 0 END)
                       FROM articles""",
                    (today or "", week_start or "", AnalysisRetryPolicy.MAX_RETRIES),
                )
                row = cursor.fetchone()
            total = row[0] or 0
            return {
                "total_articles": total,
                "articles_today": row[1] or 0,
                "articles_this_week": row[2] or 0,
                "unprocessed_articles": row[3] or 0,
                "processed_articles": total - (row[3] or 0),
                "critical_articles": row[4] or 0,
                "high_articles": row[5] or 0,
                # Visibility for the recovery loop: waiting, and out-of-attempts
                "pending_analysis_articles": row[6] or 0,
                "stalled_analysis_articles": row[7] or 0,
            }
        except sqlite3.Error as e:
            logger.error(f"Error aggregating article totals: {e}")
            return {
                "total_articles": 0, "articles_today": 0, "articles_this_week": 0,
                "processed_articles": 0, "unprocessed_articles": 0,
                "critical_articles": 0, "high_articles": 0,
                "pending_analysis_articles": 0, "stalled_analysis_articles": 0,
            }

    def get_latest_unprocessed_date(self) -> Optional[str]:
        """Publication date of the newest article still waiting for the daily
        synthesis — replaces loading every unprocessed row to read one field."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT date FROM articles WHERE processed_for_daily = 0 "
                    "ORDER BY created_at DESC, id DESC LIMIT 1"
                )
                row = cursor.fetchone()
                return row[0] if row else None
        except sqlite3.Error as e:
            logger.error(f"Error reading latest unprocessed article date: {e}")
            return None

    def get_all_articles(self) -> list:
        """Get all articles from the database."""
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT * FROM articles
                    ORDER BY created_at DESC
                """)
                articles = [dict(row) for row in cursor.fetchall()]
            logger.debug(f"Retrieved {len(articles)} articles total")
            return articles
        except sqlite3.Error as e:
            logger.error(f"Error retrieving articles: {e}")
            return []

    def get_article_titles_by_ids(self, article_ids: list) -> dict:
        """Batch {id: title} lookup (avoids full-table scans in loops)."""
        if not article_ids:
            return {}
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                placeholders = ",".join("?" * len(article_ids))
                cursor.execute(
                    f"SELECT id, title FROM articles WHERE id IN ({placeholders})",
                    list(article_ids)
                )
                return {row[0]: row[1] for row in cursor.fetchall()}
        except sqlite3.Error as e:
            logger.error(f"Error fetching article titles by ids: {e}")
            return {}

    def set_article_analysis_by_id(self, article_id: int, analysis: str) -> bool:
        """Update an article's analysis by ID (thread-safe, proper close)."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE articles SET analysis = ? WHERE id = ?",
                    (analysis, article_id)
                )
                updated = cursor.rowcount
                if updated:
                    self._sync_severity(cursor, article_id=article_id)
                conn.commit()
                return updated > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating analysis for article {article_id}: {e}")
            return False

    def get_article_id_by_link(self, link: str):
        """Get an article ID by its unique link (avoids raw sqlite3 usage in callers)."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id FROM articles WHERE link = ?", (link,))
                row = cursor.fetchone()
                return row[0] if row else None
        except sqlite3.Error as e:
            logger.debug(f"Could not retrieve article ID by link: {e}")
            return None

    def get_article_id_by_title(self, title: str):
        """Get the most recent article ID matching a title (targeted lookup
        instead of loading the whole table)."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id FROM articles WHERE title = ? ORDER BY id DESC LIMIT 1",
                    (title,)
                )
                row = cursor.fetchone()
                return row[0] if row else None
        except sqlite3.Error as e:
            logger.error(f"Error looking up article id by title: {e}")
            return None

    def mark_articles_as_processed(self, article_ids: list = None):
        """Mark articles as processed for daily synthesis."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                if article_ids is not None:
                    if not article_ids:
                        # Explicit empty list = nothing to mark. Never fall
                        # through to the "mark all" branch (data corruption).
                        logger.debug("mark_articles_as_processed called with empty list, skipping")
                        return
                    placeholders = ",".join("?" * len(article_ids))
                    cursor.execute(f"""
                        UPDATE articles
                        SET processed_for_daily = 1
                        WHERE id IN ({placeholders})
                    """, article_ids)
                else:
                    # Mark all unprocessed as processed
                    cursor.execute("""
                        UPDATE articles
                        SET processed_for_daily = 1
                        WHERE processed_for_daily = 0
                    """)
                conn.commit()
                logger.debug(f"Marked {cursor.rowcount} articles as processed")
        except sqlite3.Error as e:
            logger.error(f"Error marking articles as processed: {e}")

    def article_exists(self, link: str) -> bool:
        """Check if an article with the given link already exists."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT 1 FROM articles WHERE link = ?", (link,))
                return cursor.fetchone() is not None
        except sqlite3.Error as e:
            logger.error(f"Error checking article existence: {e}")
            return False

    def export_to_json(self, output_file: str = None):
        """Export articles to JSON for backward compatibility."""
        output_file = output_file or Config.JSON_DATABASE_FILE
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("SELECT * FROM articles ORDER BY id ASC")
                articles = [dict(row) for row in cursor.fetchall()]

            with open(output_file, "w", encoding="utf-8") as f:
                json.dump(articles, f, indent=4, ensure_ascii=False)
            logger.info(f"Exported {len(articles)} articles to {output_file}")
        except (sqlite3.Error, IOError) as e:
            logger.error(f"Error exporting to JSON: {e}")

    def import_from_json(self, json_file: str = None):
        """Import articles from existing JSON database."""
        json_file = json_file or Config.JSON_DATABASE_FILE
        if not Path(json_file).exists():
            logger.debug(f"JSON file not found: {json_file}")
            return

        try:
            with open(json_file, "r", encoding="utf-8") as f:
                articles = json.load(f)

            imported_count = 0
            for article in articles:
                if self.add_article(
                    source=article.get("source", ""),
                    title=article.get("titre", ""),
                    content=article.get("contenu", ""),
                    link=article.get("lien", ""),
                    date=article.get("date", "")
                ):
                    if article.get("traite_pour_synthese", False):
                        # Mark as processed if it was in the old database
                        with self._get_connection() as conn:
                            cursor = conn.cursor()
                            cursor.execute(
                                "UPDATE articles SET processed_for_daily = 1 WHERE link = ?",
                                (article.get("lien", ""),)
                            )
                            conn.commit()
                    imported_count += 1

            logger.info(f"Imported {imported_count} articles from {json_file}")
        except (json.JSONDecodeError, IOError, KeyError) as e:
            logger.error(f"Error importing from JSON: {e}")

    def get_all_links(self) -> set:
        """Get all existing article links (for deduplication)."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT link FROM articles")
                return {row[0] for row in cursor.fetchall()}
        except sqlite3.Error as e:
            logger.error(f"Error retrieving links: {e}")
            return set()

    @staticmethod
    def _hash_content(content: str) -> str:
        """Generate a hash of content for deduplication fallback."""
        return hashlib.sha256(content.encode()).hexdigest()

    def create_topic(self, main_title: str, embedding: bytes = None) -> int:
        """
        Create a new topic for semantic clustering.

        Args:
            main_title: Representative title for the topic
            embedding: Serialized embedding vector (optional but recommended)

        Returns:
            Topic ID if created successfully, None on error
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO topics (main_title, embedding)
                    VALUES (?, ?)
                """, (main_title, embedding))
                conn.commit()
                topic_id = cursor.lastrowid
                logger.debug(f"Topic created: {main_title} (ID: {topic_id})")
                return topic_id
        except sqlite3.Error as e:
            logger.error(f"Error creating topic: {e}")
            return None

    def update_topic_embedding(self, topic_id: int, embedding: bytes) -> bool:
        """
        Update the embedding vector for a topic.

        Args:
            topic_id: Topic ID
            embedding: Serialized embedding vector

        Returns:
            True if updated, False otherwise
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE topics
                    SET embedding = ?
                    WHERE id = ?
                """, (embedding, topic_id))
                conn.commit()
                success = cursor.rowcount > 0
                if success:
                    logger.debug(f"Embedding updated for topic {topic_id}")
                return success
        except sqlite3.Error as e:
            logger.error(f"Error updating topic embedding: {e}")
            return False

    def add_article_to_topic(self, article_id: int, topic_id: int) -> bool:
        """
        Link an article to a topic. Also updates the topic's latest_article_date
        so topics can be ordered by their most recent article in the timeline.

        Args:
            article_id: Article ID
            topic_id: Topic ID

        Returns:
            True if successful, False otherwise
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT OR IGNORE INTO article_topics (article_id, topic_id)
                    VALUES (?, ?)
                """, (article_id, topic_id))

                # Update topic's latest_article_date to the max of current and article's date
                cursor.execute("""
                    UPDATE topics
                    SET latest_article_date = (
                        SELECT MAX(a.date)
                        FROM articles a
                        JOIN article_topics at ON a.id = at.article_id
                        WHERE at.topic_id = ?
                    ),
                    processed_for_summary = 0
                    WHERE id = ?
                """, (topic_id, topic_id))
                # Single commit: link + metadata update are atomic together
                conn.commit()
                return True
        except sqlite3.Error as e:
            logger.error(f"Error adding article to topic: {e}")
            return False

    def remove_article_from_topic(self, article_id: int, topic_id: int) -> bool:
        """
        Remove an article from a topic.

        Args:
            article_id: Article ID
            topic_id: Topic ID

        Returns:
            True if successful, False otherwise
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    DELETE FROM article_topics
                    WHERE article_id = ? AND topic_id = ?
                """, (article_id, topic_id))
                conn.commit()
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error removing article from topic: {e}")
            return False

    def delete_topic(self, topic_id: int) -> bool:
        """
        Delete a topic and all its article associations.

        Args:
            topic_id: Topic ID

        Returns:
            True if successful, False otherwise
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                # Delete article associations first (foreign key constraint)
                cursor.execute("DELETE FROM article_topics WHERE topic_id = ?", (topic_id,))
                # Delete the topic
                cursor.execute("DELETE FROM topics WHERE id = ?", (topic_id,))
                conn.commit()
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error deleting topic: {e}")
            return False

    def get_topics_needing_rapid_alert_retry(self, limit: int = 5) -> list:
        """
        Get topics for which a rapid alert has not been sent, and which are old enough to retry.

        Args:
            limit: Maximum number of topics to retrieve.

        Returns:
            List of topic dicts.
        """
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                # Select topics where rapid_alert_sent is 0 and created more than 5 minutes ago
                cursor.execute("""
                    SELECT id, main_title
                    FROM topics
                    WHERE rapid_alert_sent = 0
                      AND created_at <= STRFTIME('%Y-%m-%d %H:%M:%S', DATETIME('now', '-5 minutes'))
                    LIMIT ?
                """, (limit,))
                topics = [dict(row) for row in cursor.fetchall()]
            logger.debug(f"Retrieved {len(topics)} topics needing rapid alert retry.")
            return topics
        except sqlite3.Error as e:
            logger.error(f"Error retrieving topics needing rapid alert retry: {e}")
            return []

    def set_rapid_alert_sent_status(self, topic_id: int, status: bool) -> bool:
        """
        Set the rapid_alert_sent status for a topic.

        Args:
            topic_id: ID of the topic.
            status: Boolean indicating whether the rapid alert was sent (True) or not (False).

        Returns:
            True if successful, False otherwise.
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE topics
                    SET rapid_alert_sent = ?
                    WHERE id = ?
                """, (1 if status else 0, topic_id))
                conn.commit()
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error setting rapid_alert_sent status for topic {topic_id}: {e}")
            return False

    def get_unsummarized_topics_for_date(self, target_date: str) -> list:
        """
        Get topics created on a specific date that have not yet been summarized.

        Args:
            target_date: Date string in "YYYY-MM-DD" format.

        Returns:
            List of topic dicts.
        """
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT t.id, t.main_title, COUNT(DISTINCT at.article_id) as article_count
                    FROM topics t
                    LEFT JOIN article_topics at ON t.id = at.topic_id
                    WHERE t.created_at LIKE ? AND t.processed_for_summary = 0
                    GROUP BY t.id
                    ORDER BY t.created_at ASC
                """, (f"{target_date}%",))
                topics = [dict(row) for row in cursor.fetchall()]
            logger.debug(f"Retrieved {len(topics)} unsummarized topics for {target_date}")
            return topics
        except sqlite3.Error as e:
            logger.error(f"Error retrieving unsummarized topics for {target_date}: {e}")
            return []

    def get_topic_by_id(self, topic_id: int) -> dict:
        """
        Get topic details by ID.

        Args:
            topic_id: Topic ID

        Returns:
            Topic dict or None if not found
        """
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("SELECT * FROM topics WHERE id = ?", (topic_id,))
                row = cursor.fetchone()
                if row:
                    topic = dict(row)
                    # Deserialize embedding if present
                    if topic.get('embedding'):
                        try:
                            import numpy as np
                            topic['embedding'] = np.frombuffer(topic['embedding'], dtype=np.float32)
                        except Exception as e:
                            logger.warning(f"Failed to deserialize embedding for topic {topic_id}: {e}")
                            topic['embedding'] = None
                    return topic
                return None
        except sqlite3.Error as e:
            logger.error(f"Error retrieving topic: {e}")
            return None

    def get_all_topics_with_embeddings(self, processed_only: bool = False) -> list:
        """
        Get all topics with their embeddings deserialized.

        Args:
            processed_only: If True, only return processed topics

        Returns:
            List of topic dicts with 'embedding' as numpy array
        """
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                
                if processed_only:
                    cursor.execute("SELECT * FROM topics WHERE processed_for_summary = 1 ORDER BY created_at DESC")
                else:
                    cursor.execute("SELECT * FROM topics ORDER BY created_at DESC")
                
                topics = []
                for row in cursor.fetchall():
                    topic = dict(row)
                    # Deserialize embedding if present
                    if topic.get('embedding'):
                        try:
                            import numpy as np
                            topic['embedding'] = np.frombuffer(topic['embedding'], dtype=np.float32)
                        except Exception as e:
                            logger.warning(f"Failed to deserialize embedding for topic {topic['id']}: {e}")
                            topic['embedding'] = None
                    topics.append(topic)
                
                logger.debug(f"Retrieved {len(topics)} topics with embeddings")
                return topics
        except sqlite3.Error as e:
            logger.error(f"Error retrieving topics: {e}")
            return []

    def get_topic_linked_articles(self, topic_id: int) -> list:
        """
        Get all articles linked to a topic.

        Args:
            topic_id: Topic ID

        Returns:
            List of article dicts linked to the topic
        """
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT a.* FROM articles a
                    JOIN article_topics at ON a.id = at.article_id
                    WHERE at.topic_id = ?
                    ORDER BY a.created_at DESC
                """, (topic_id,))
                articles = [dict(row) for row in cursor.fetchall()]
                return articles
        except sqlite3.Error as e:
            logger.error(f"Error retrieving topic articles: {e}")
            return []

    def mark_topics_as_summarized(self, topic_ids: list[int]):
        """Mark topics as processed for summary."""
        if not topic_ids:
            return

        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                placeholders = ",".join("?" * len(topic_ids))
                cursor.execute(f"""
                    UPDATE topics
                    SET processed_for_summary = 1
                    WHERE id IN ({placeholders})
                """, topic_ids)
                conn.commit()
                logger.debug(f"Marked {cursor.rowcount} topics as summarized")
        except sqlite3.Error as e:
            logger.error(f"Error marking topics as summarized: {e}")

    def mark_topic_processed(self, topic_id: int) -> bool:
        """
        Mark a topic as processed for summary.

        Args:
            topic_id: Topic ID

        Returns:
            True if successful, False otherwise
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE topics
                    SET processed_for_summary = 1
                    WHERE id = ?
                """, (topic_id,))
                conn.commit()
                logger.debug(f"Topic {topic_id} marked as processed")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error marking topic processed: {e}")
            return False

    def suggest_tag(self, tag: str, category: str = None, article_title: str = None, article_id: int = None) -> bool:
        """
        Record a suggested tag detected by AI from an article.
        Upserts: increments count if tag already exists, inserts if new.

        Args:
            tag: Suggested tag (e.g., "#BlackSuit")
            category: Optional category hint (e.g., "Threat_Actors")
            article_title: Title of the article where it was detected
            article_id: ID of the article (for retroactive tag assignment)

        Returns:
            True if successful
        """
        import json
        MAX_TRACKED_ARTICLE_IDS = 200
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                # Serialize concurrent suggestions of the same tag: take the
                # write lock first so the read-modify-write cannot lose counts.
                cursor.execute("BEGIN IMMEDIATE")
                # Check if tag already exists
                cursor.execute(
                    "SELECT id, article_count, sample_articles, article_ids FROM suggested_tags WHERE tag = ?",
                    (tag,)
                )
                existing = cursor.fetchone()

                if existing:
                    # Increment count in SQL (not from Python value) and update last_seen
                    tag_id, count, samples_json, ids_json = existing
                    samples = json.loads(samples_json) if samples_json else []
                    article_ids = json.loads(ids_json) if ids_json else []

                    if article_title and article_title not in samples:
                        samples.append(article_title)
                        samples = samples[:5]  # Keep last 5 samples

                    if article_id and article_id not in article_ids:
                        article_ids.append(article_id)
                        # Bound the JSON blob so it cannot grow indefinitely
                        if len(article_ids) > MAX_TRACKED_ARTICLE_IDS:
                            article_ids = article_ids[-MAX_TRACKED_ARTICLE_IDS:]

                    cursor.execute("""
                        UPDATE suggested_tags
                        SET article_count = article_count + 1,
                            last_seen = CURRENT_TIMESTAMP,
                            sample_articles = ?,
                            article_ids = ?
                        WHERE id = ?
                    """, (json.dumps(samples), json.dumps(article_ids), tag_id))
                    logger.debug(f"Suggested tag '{tag}' count incremented to {count + 1}")
                else:
                    # New suggestion
                    samples = [article_title] if article_title else []
                    article_ids = [article_id] if article_id else []
                    cursor.execute("""
                        INSERT INTO suggested_tags (tag, category, article_count, sample_articles, article_ids)
                        VALUES (?, ?, 1, ?, ?)
                    """, (tag, category, json.dumps(samples), json.dumps(article_ids)))
                    logger.info(f"New tag suggested: {tag} (category: {category or 'unknown'})")

                conn.commit()
                return True
        except sqlite3.Error as e:
            logger.error(f"Error suggesting tag: {e}")
            return False

    def get_suggested_tags(self, status: str = "pending") -> list:
        """
        Get suggested tags filtered by status.

        Args:
            status: 'pending', 'approved', or 'rejected'

        Returns:
            List of suggested tag dicts
        """
        import json
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT * FROM suggested_tags
                    WHERE status = ?
                    ORDER BY article_count DESC, last_seen DESC
                """, (status,))
                results = []
                for row in cursor.fetchall():
                    tag = dict(row)
                    if tag.get('sample_articles'):
                        tag['sample_articles'] = json.loads(tag['sample_articles'])
                    if tag.get('article_ids'):
                        tag['article_ids'] = json.loads(tag['article_ids'])
                    else:
                        tag['article_ids'] = []
                    results.append(tag)
                return results
        except sqlite3.Error as e:
            logger.error(f"Error getting suggested tags: {e}")
            return []

    def auto_approve_tags(self, min_count: int = 3, category_hint: str = None) -> list:
        """
        Auto-approve suggested tags that have reached a minimum mention count.
        Retroactively applies the tag to all articles that originally triggered it,
        then scans the full article database for additional matches.

        Tags approved this way are marked 'approved' in the DB and their names
        are returned so the caller can persist them to tags.json.

        Args:
            min_count: Minimum article_count required for auto-approval
            category_hint: Optional category to assign (e.g., "Threat_Actors")

        Returns:
            List of dicts with 'tag', 'category', 'articles_updated', and 'retroactive_count' keys
        """
        import json
        try:
            # Phase 1: read candidates (connection closed before any writes)
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, tag, category, article_ids FROM suggested_tags
                    WHERE status = 'pending' AND article_count >= ?
                """, (min_count,))
                candidates = cursor.fetchall()

            if not candidates:
                return []

            approved = []
            for tag_id, tag, existing_category, ids_json in candidates:
                category = category_hint or existing_category or "Threat_Actors"

                # Phase 2: apply the tag FIRST, with its own connection.
                # (Running these while holding an open write transaction on the
                # outer connection deadlocked SQLite: "database is locked" after
                # 2 × busy_timeout, tags approved but never applied.)
                article_ids = json.loads(ids_json) if ids_json else []
                articles_updated = 0
                if article_ids:
                    articles_updated = self.add_tag_to_articles(article_ids, tag)
                    logger.info(f"Retroactively applied {tag} to {articles_updated} original article(s)")

                retroactive = 0
                keyword_mappings = self._get_keyword_for_tag(tag)
                if keyword_mappings:
                    retroactive = self.retroactive_tag_articles(tag, keyword_mappings)
                    logger.info(f"Retroactively scanned: {retroactive} additional articles matched {tag}")

                # Phase 3: only mark approved once the application succeeded
                with self._get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        UPDATE suggested_tags
                        SET status = 'approved', category = ?
                        WHERE id = ?
                    """, (category, tag_id))
                    conn.commit()

                approved.append({
                    "tag": tag,
                    "category": category,
                    "articles_updated": articles_updated,
                    "retroactive_count": retroactive,
                })
                logger.info(f"Auto-approved tag: {tag} (count threshold met, category: {category})")

            return approved
        except sqlite3.Error as e:
            logger.error(f"Error auto-approving tags: {e}")
            return []

    def _get_keyword_for_tag(self, tag: str) -> list:
        """Get keyword list for a tag from tags.json (for retroactive scanning)."""
        import json
        import os
        tags_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tags.json")
        if not os.path.exists(tags_file):
            return []
        try:
            with open(tags_file, "r") as f:
                config = json.load(f)
            # Search all categories in keyword_mappings
            for cat_mapping in config.get("keyword_mappings", {}).values():
                if tag in cat_mapping:
                    return cat_mapping[tag]
            # Fallback: use tag name without # as keyword
            if tag.startswith("#"):
                return [tag[1:].lower()]
            return [tag.lower()]
        except Exception:
            return []

    def get_approved_tags_for_persistence(self) -> dict:
        """
        Get all approved suggested tags organized by category for tags.json persistence.

        Returns:
            Dict mapping categories to lists of tag names
        """
        import json
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT tag, category FROM suggested_tags
                    WHERE status = 'approved'
                    ORDER BY article_count DESC
                """)
                result = {}
                for tag, category in cursor.fetchall():
                    cat = category or "Threat_Actors"
                    if cat not in result:
                        result[cat] = []
                    result[cat].append(tag)
                return result
        except sqlite3.Error as e:
            logger.error(f"Error getting approved tags: {e}")
            return {}

    def approve_tag(self, tag_id: int, category: str = None) -> bool:
        """
        Approve a suggested tag and add it to the controlled vocabulary.

        Args:
            tag_id: Suggested tag ID
            category: Category to assign the tag to (e.g., "Threat_Actors")

        Returns:
            True if successful
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE suggested_tags
                    SET status = 'approved', category = COALESCE(?, category)
                    WHERE id = ?
                """, (category, tag_id))
                conn.commit()
                logger.info(f"Tag #{tag_id} approved")
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error approving tag: {e}")
            return False

    def reject_tag(self, tag_id: int) -> bool:
        """
        Reject a suggested tag.

        Args:
            tag_id: Suggested tag ID

        Returns:
            True if successful
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE suggested_tags
                    SET status = 'rejected'
                    WHERE id = ?
                """, (tag_id,))
                conn.commit()
                logger.info(f"Tag #{tag_id} rejected")
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error rejecting tag: {e}")
            return False

    def purge_stale_approved_tags(self, days_inactive: int = 90) -> list:
        """
        Remove approved tags that haven't been seen in the configured number of days.

        Args:
            days_inactive: Tags not seen in this many days are purged

        Returns:
            List of purged tag names
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT tag, category FROM suggested_tags
                    WHERE status = 'approved' AND last_seen < date('now', '-' || ? || ' days')
                """, (days_inactive,))
                stale = cursor.fetchall()

                purged = []
                for tag, category in stale:
                    cursor.execute("""
                        DELETE FROM suggested_tags WHERE tag = ? AND status = 'approved'
                    """, (tag,))
                    purged.append({"tag": tag, "category": category or "Unknown"})
                    logger.info(f"Purged stale approved tag: {tag} (not seen in {days_inactive} days)")

                conn.commit()
                return purged
        except sqlite3.Error as e:
            logger.error(f"Error purging stale tags: {e}")
            return []

    def delete_suggested_tag(self, tag_id: int) -> bool:
        """
        Delete a suggested tag record entirely.

        Args:
            tag_id: Suggested tag ID

        Returns:
            True if successful
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM suggested_tags WHERE id = ?", (tag_id,))
                conn.commit()
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error deleting suggested tag: {e}")
            return False

    def get_trending_topic_map_data(self, retention_hours: int, min_articles: int) -> tuple[dict, dict, dict]:
        """
        Build a mapping of article_id -> topic_id for topics that meet
        the trending threshold (article_count >= min_articles)
        AND have at least one recent article within retention_hours.
        
        Also returns topic_id -> latest_article_date for sort override
        and topic_id -> list of related article source info.
        """
        from datetime import datetime, timedelta, timezone
        # articles.created_at is stored in UTC (CURRENT_TIMESTAMP); compare in UTC
        limit_date = (datetime.now(timezone.utc) - timedelta(hours=retention_hours)).strftime("%Y-%m-%d %H:%M:%S")

        trending_articles = {}  # article_id -> topic_id
        topic_latest_dates = {}  # topic_id -> latest_article_date
        topic_articles = {}  # topic_id -> list of {source, title, link, date, id}
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()

                # One row per (topic, article). The previous version joined
                # article_topics TWICE (a cartesian product), so the windowed
                # count was n² instead of n — the trending threshold was
                # effectively sqrt'd and related articles were duplicated.
                cur.execute("""
                WITH TopicArticleCounts AS (
                    SELECT
                        t.id AS topic_id,
                        t.latest_article_date,
                        a.id AS article_id,
                        a.title,
                        a.source,
                        a.link,
                        a.date,
                        COUNT(*) OVER (PARTITION BY t.id) as article_count_for_topic,
                        MAX(a.created_at) OVER (PARTITION BY t.id) as latest_article_created_at
                    FROM topics t
                    JOIN article_topics at ON t.id = at.topic_id
                    JOIN articles a ON at.article_id = a.id
                )
                SELECT
                    topic_id,
                    latest_article_date,
                    article_id,
                    title,
                    source,
                    link,
                    date
                FROM TopicArticleCounts
                WHERE article_count_for_topic >= ?
                  AND latest_article_created_at >= ?
                ORDER BY latest_article_date DESC, date DESC
                """, (min_articles, limit_date))

                for row in cur.fetchall():
                    topic_id = row["topic_id"]
                    article_id = row["article_id"]

                    trending_articles[article_id] = topic_id
                    topic_latest_dates[topic_id] = row["latest_article_date"]

                    if topic_id not in topic_articles:
                        topic_articles[topic_id] = []
                    
                    topic_articles[topic_id].append({
                        "id": article_id,
                        "title": row["title"],
                        "source": row["source"],
                        "link": row["link"],
                        "date": row["date"],
                    })
            logger.debug(f"Built trending topic map with {len(topic_latest_dates)} topics")
            return trending_articles, topic_latest_dates, topic_articles
        except Exception as e:
            logger.error(f"Failed to build trending topic map: {e}", exc_info=True)
            return {}, {}, {}

    # ==================== Settings Methods ====================

    def get_setting(self, key: str, default=None):
        """Get a setting value by key."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
                row = cursor.fetchone()
                if row:
                    return json.loads(row[0])
                return default
        except Exception as e:
            logger.error(f"Error getting setting {key}: {e}")
            return default

    def set_setting(self, key: str, value, category: str = "general") -> bool:
        """Set a setting value, inserting if it doesn't exist."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO settings (key, value, category) VALUES (?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET value = ?, category = ?, updated_at = CURRENT_TIMESTAMP""",
                    (key, json.dumps(value), category, json.dumps(value), category)
                )
                conn.commit()
                return True
        except sqlite3.Error as e:
            logger.error(f"Error setting {key}: {e}")
            return False

    def get_all_settings(self, category: str = None) -> dict:
        """Get all settings, optionally filtered by category."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                if category:
                    cursor.execute("SELECT key, value FROM settings WHERE category = ?", (category,))
                else:
                    cursor.execute("SELECT key, value FROM settings")
                return {row[0]: json.loads(row[1]) for row in cursor.fetchall()}
        except Exception as e:
            logger.error(f"Error getting settings: {e}")
            return {}

    def delete_setting(self, key: str) -> bool:
        """Delete a setting by key."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM settings WHERE key = ?", (key,))
                conn.commit()
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error deleting setting {key}: {e}")
            return False

    # ==================== Users Methods ====================

    def create_user(self, username: str, password_hash: str, role: str = "user",
                    email: str = None, display_name: str = None,
                    must_change_password: bool = False) -> Optional[int]:
        """Create a user. Returns the new user id, or None on conflict/error."""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    """INSERT INTO users (username, email, display_name, password_hash,
                                          role, must_change_password)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (username, email, display_name, password_hash, role,
                     1 if must_change_password else 0)
                )
                conn.commit()
                return cursor.lastrowid
        except sqlite3.IntegrityError:
            logger.warning(f"create_user: username already exists: {username}")
            return None
        except sqlite3.Error as e:
            logger.error(f"Error creating user {username}: {e}")
            return None

    def get_user_by_username(self, username: str) -> Optional[dict]:
        """Get a user by username (includes password_hash — for login only)."""
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT * FROM users WHERE username = ?", (username,)
                ).fetchone()
                return dict(row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error getting user {username}: {e}")
            return None

    def get_user_by_id(self, user_id: int) -> Optional[dict]:
        """Get a user by id (includes password_hash — never expose directly)."""
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                return dict(row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error getting user {user_id}: {e}")
            return None

    def list_users(self) -> list:
        """List all users WITHOUT password_hash."""
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    """SELECT id, username, email, display_name, role, is_active,
                              must_change_password, created_at, last_login
                       FROM users ORDER BY created_at, id"""
                ).fetchall()
                return [dict(r) for r in rows]
        except sqlite3.Error as e:
            logger.error(f"Error listing users: {e}")
            return []

    # Whitelist of directly updatable user columns
    _USER_UPDATABLE = {"email", "display_name", "role", "is_active",
                       "password_hash", "must_change_password", "last_login"}

    def update_user(self, user_id: int, **fields) -> bool:
        """Update whitelisted user fields. Returns True on success."""
        updates = {k: v for k, v in fields.items() if k in self._USER_UPDATABLE}
        if not updates:
            return False
        # Normalize booleans
        for bool_field in ("is_active", "must_change_password"):
            if bool_field in updates:
                updates[bool_field] = 1 if updates[bool_field] else 0
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    f"UPDATE users SET {set_clause} WHERE id = ?",
                    (*updates.values(), user_id)
                )
                conn.commit()
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating user {user_id}: {e}")
            return False

    def delete_user(self, user_id: int) -> bool:
        """Delete a user and all their sessions."""
        try:
            with self._get_connection() as conn:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                cursor = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
                conn.commit()
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error deleting user {user_id}: {e}")
            return False

    def count_active_admins(self) -> int:
        """Number of active users with the admin role."""
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = 1"
                ).fetchone()
                return row[0] if row else 0
        except sqlite3.Error as e:
            logger.error(f"Error counting admins: {e}")
            return 0

    def has_role(self, role: str) -> bool:
        """True if at least one (active or not) user has the given role."""
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM users WHERE role = ?", (role,)
                ).fetchone()
                return bool(row and row[0] > 0)
        except sqlite3.Error as e:
            logger.error(f"Error checking role {role}: {e}")
            return False

    # ==================== Sessions Methods ====================

    def create_session(self, token_hash: str, user_id: int, expires_at: str) -> bool:
        """Store a new session (token hash + expiry, UTC-strings)."""
        try:
            with self._get_connection() as conn:
                conn.execute(
                    "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                    (token_hash, user_id, expires_at)
                )
                conn.commit()
                return True
        except sqlite3.Error as e:
            logger.error(f"Error creating session: {e}")
            return False

    def get_session_user(self, token_hash: str) -> Optional[dict]:
        """Return the active, non-expired user bound to a session token hash."""
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    """SELECT u.*, s.token_hash AS session_token_hash,
                              s.expires_at AS session_expires_at
                       FROM sessions s
                       JOIN users u ON u.id = s.user_id
                       WHERE s.token_hash = ?
                         AND s.expires_at > datetime('now')
                         AND u.is_active = 1""",
                    (token_hash,)
                ).fetchone()
                return dict(row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error resolving session: {e}")
            return None

    def delete_session(self, token_hash: str) -> bool:
        """Revoke a single session."""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "DELETE FROM sessions WHERE token_hash = ?", (token_hash,)
                )
                conn.commit()
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error deleting session: {e}")
            return False

    def delete_user_sessions(self, user_id: int, except_token_hash: str = None) -> int:
        """Revoke all sessions of a user, optionally keeping one (current session)."""
        try:
            with self._get_connection() as conn:
                if except_token_hash:
                    cursor = conn.execute(
                        "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                        (user_id, except_token_hash)
                    )
                else:
                    cursor = conn.execute(
                        "DELETE FROM sessions WHERE user_id = ?", (user_id,)
                    )
                conn.commit()
                # NOTE: caller can pass its own token to keep the current session alive
                return cursor.rowcount
        except sqlite3.Error as e:
            logger.error(f"Error deleting sessions for user {user_id}: {e}")
            return 0

    def purge_expired_sessions(self) -> int:
        """Delete already-expired sessions. Returns number removed."""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "DELETE FROM sessions WHERE expires_at <= datetime('now')"
                )
                conn.commit()
                return cursor.rowcount
        except sqlite3.Error as e:
            logger.error(f"Error purging sessions: {e}")
            return 0

    # ==================== API Keys Methods ====================

    def create_api_key(self, name: str, key_hash: str, key_prefix: str,
                       role: str = "user", created_by: int = None,
                       expires_at: str = None) -> Optional[int]:
        """Store a new API key (hash only). Returns the key id."""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    """INSERT INTO api_keys (name, key_hash, key_prefix, role,
                                             created_by, expires_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (name, key_hash, key_prefix, role, created_by, expires_at)
                )
                conn.commit()
                return cursor.lastrowid
        except sqlite3.Error as e:
            logger.error(f"Error creating API key {name}: {e}")
            return None

    def list_api_keys(self) -> list:
        """List API keys WITHOUT the secret hash."""
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    """SELECT k.id, k.name, k.key_prefix, k.role, k.created_at,
                              k.last_used_at, k.expires_at, k.is_active,
                              u.username AS created_by_username
                       FROM api_keys k
                       LEFT JOIN users u ON u.id = k.created_by
                       ORDER BY k.created_at DESC, k.id DESC"""
                ).fetchall()
                return [dict(r) for r in rows]
        except sqlite3.Error as e:
            logger.error(f"Error listing API keys: {e}")
            return []

    def get_active_api_key(self, key_hash: str) -> Optional[dict]:
        """Resolve an API key by hash: active and not expired only."""
        try:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    """SELECT * FROM api_keys
                       WHERE key_hash = ?
                         AND is_active = 1
                         AND (expires_at IS NULL OR expires_at > datetime('now'))""",
                    (key_hash,)
                ).fetchone()
                return dict(row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error resolving API key: {e}")
            return None

    def touch_api_key(self, key_id: int):
        """Update last_used_at (throttled by the caller)."""
        try:
            with self._get_connection() as conn:
                conn.execute(
                    "UPDATE api_keys SET last_used_at = datetime('now') WHERE id = ?",
                    (key_id,)
                )
                conn.commit()
        except sqlite3.Error as e:
            logger.error(f"Error touching API key {key_id}: {e}")

    def update_api_key(self, key_id: int, name: str = None, is_active: bool = None) -> bool:
        """Rename and/or (de)activate an API key."""
        try:
            with self._get_connection() as conn:
                if name is not None:
                    conn.execute("UPDATE api_keys SET name = ? WHERE id = ?", (name, key_id))
                if is_active is not None:
                    conn.execute("UPDATE api_keys SET is_active = ? WHERE id = ?",
                                 (1 if is_active else 0, key_id))
                conn.commit()
                return True
        except sqlite3.Error as e:
            logger.error(f"Error updating API key {key_id}: {e}")
            return False

    def delete_api_key(self, key_id: int) -> bool:
        """Revoke (delete) an API key."""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute("DELETE FROM api_keys WHERE id = ?", (key_id,))
                conn.commit()
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error deleting API key {key_id}: {e}")
            return False
