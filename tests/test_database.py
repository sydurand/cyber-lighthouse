"""Tests for database.py module."""
import pytest
import sqlite3
from unittest.mock import patch, MagicMock
from database import Database


class TestDatabase:
    """Test suite for Database class."""

    @pytest.fixture
    def db(self, mock_config):
        """Create a test database instance."""
        with patch('database.Config', mock_config):
            with patch('database.logger'):
                database = Database(db_file=mock_config.DATABASE_FILE)
                yield database

    def test_database_initialization(self, db):
        """Test that database is properly initialized with schema."""
        # Check that database file exists
        assert db.db_file is not None

        # Check that tables exist
        with sqlite3.connect(db.db_file) as conn:
            cursor = conn.cursor()

            # Check articles table
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='articles'")
            assert cursor.fetchone() is not None

            # Check topics table
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='topics'")
            assert cursor.fetchone() is not None

            # Check article_topics table
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='article_topics'")
            assert cursor.fetchone() is not None

    def test_add_article_success(self, db):
        """Test adding a new article to the database."""
        result = db.add_article(
            source="CISA",
            title="Test Article",
            content="This is test content",
            link="https://example.com/test-article",
            date="2026-03-30"
        )

        assert result is True

        # Verify article was added
        with sqlite3.connect(db.db_file) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM articles WHERE link = ?", ("https://example.com/test-article",))
            article = cursor.fetchone()
            assert article is not None

    def test_add_article_duplicate_link(self, db):
        """Test that adding an article with duplicate link fails."""
        link = "https://example.com/duplicate"

        # Add first article
        result1 = db.add_article(
            source="CISA",
            title="Article 1",
            content="Content 1",
            link=link,
            date="2026-03-30"
        )
        assert result1 is True

        # Try to add duplicate
        result2 = db.add_article(
            source="BleepingComputer",
            title="Article 2",
            content="Content 2",
            link=link,
            date="2026-03-30"
        )
        assert result2 is False

    def test_article_exists(self, db):
        """Test checking if an article exists."""
        link = "https://example.com/test"

        # Add article
        db.add_article(
            source="CISA",
            title="Test",
            content="Content",
            link=link,
            date="2026-03-30"
        )

        # Check existence
        assert db.article_exists(link) is True
        assert db.article_exists("https://example.com/nonexistent") is False

    def test_get_all_articles(self, db, sample_articles):
        """Test retrieving all articles."""
        # Add sample articles
        for article in sample_articles:
            db.add_article(
                source=article["source"],
                title=article["title"],
                content=article["content"],
                link=article["link"],
                date=article["date"]
            )

        # Get all articles
        articles = db.get_all_articles()
        assert len(articles) == 3
        assert articles[0]["title"] == sample_articles[0]["title"]

    def test_get_unprocessed_articles(self, db, sample_articles):
        """Test retrieving unprocessed articles."""
        # Add articles
        for article in sample_articles:
            db.add_article(
                source=article["source"],
                title=article["title"],
                content=article["content"],
                link=article["link"],
                date=article["date"]
            )

        # All should be unprocessed initially
        unprocessed = db.get_unprocessed_articles()
        assert len(unprocessed) == 3

        # Mark some as processed
        article_ids = [a["id"] for a in unprocessed[:1]]
        db.mark_articles_as_processed(article_ids)

        # Check that only 2 remain unprocessed
        unprocessed = db.get_unprocessed_articles()
        assert len(unprocessed) == 2

    def test_mark_articles_as_processed(self, db, sample_articles):
        """Test marking articles as processed."""
        # Add articles
        for article in sample_articles:
            db.add_article(
                source=article["source"],
                title=article["title"],
                content=article["content"],
                link=article["link"],
                date=article["date"]
            )

        articles = db.get_all_articles()
        article_ids = [a["id"] for a in articles[:2]]

        # Mark as processed
        db.mark_articles_as_processed(article_ids)

        # Verify
        unprocessed = db.get_unprocessed_articles()
        assert len(unprocessed) == 1

    def test_get_all_links(self, db, sample_articles):
        """Test retrieving all article links."""
        for article in sample_articles:
            db.add_article(
                source=article["source"],
                title=article["title"],
                content=article["content"],
                link=article["link"],
                date=article["date"]
            )

        links = db.get_all_links()
        assert len(links) == 3
        assert "https://cisa.gov/advisory/cve-2026-1234" in links

    def test_create_topic(self, db):
        """Test creating a new topic."""
        topic_id = db.create_topic("Test Topic")

        assert topic_id is not None
        assert isinstance(topic_id, int)

        # Verify topic was created
        topic = db.get_topic_by_id(topic_id)
        assert topic is not None
        assert topic["main_title"] == "Test Topic"
        assert topic["processed_for_summary"] == 0

    def test_add_article_to_topic(self, db):
        """Test linking an article to a topic."""
        # Create topic and article
        topic_id = db.create_topic("Security Vulnerability")
        db.add_article(
            source="CISA",
            title="CVE Test",
            content="Vulnerability details",
            link="https://example.com/cve",
            date="2026-03-30"
        )

        # Get article ID
        articles = db.get_all_articles()
        article_id = articles[0]["id"]

        # Link article to topic
        result = db.add_article_to_topic(article_id, topic_id)
        assert result is True

        # Verify link
        linked_articles = db.get_topic_linked_articles(topic_id)
        assert len(linked_articles) == 1
        assert linked_articles[0]["id"] == article_id

    def test_get_topic_linked_articles(self, db, sample_articles):
        """Test retrieving articles linked to a topic."""
        # Create topic
        topic_id = db.create_topic("Test Topic")

        # Add articles and link them
        article_ids = []
        for article in sample_articles[:2]:
            db.add_article(
                source=article["source"],
                title=article["title"],
                content=article["content"],
                link=article["link"],
                date=article["date"]
            )

        articles = db.get_all_articles()
        for article in articles[:2]:
            db.add_article_to_topic(article["id"], topic_id)

        # Retrieve linked articles
        linked = db.get_topic_linked_articles(topic_id)
        assert len(linked) == 2

    def test_mark_topic_processed(self, db):
        """Test marking a topic as processed."""
        topic_id = db.create_topic("Test Topic")

        # Verify initial state
        topic = db.get_topic_by_id(topic_id)
        assert topic["processed_for_summary"] == 0

        # Mark as processed
        result = db.mark_topic_processed(topic_id)
        assert result is True

        # Verify
        topic = db.get_topic_by_id(topic_id)
        assert topic["processed_for_summary"] == 1

    def test_hash_content(self):
        """Test content hashing."""
        content1 = "This is test content"
        content2 = "This is test content"
        content3 = "Different content"

        hash1 = Database._hash_content(content1)
        hash2 = Database._hash_content(content2)
        hash3 = Database._hash_content(content3)

        assert hash1 == hash2  # Same content should produce same hash
        assert hash1 != hash3  # Different content should produce different hash
        assert len(hash1) == 64  # SHA256 produces 64 hex characters

    def test_export_to_json(self, db, sample_articles, tmp_path):
        """Test exporting articles to JSON."""
        # Add articles
        for article in sample_articles:
            db.add_article(
                source=article["source"],
                title=article["title"],
                content=article["content"],
                link=article["link"],
                date=article["date"]
            )

        # Export
        output_file = str(tmp_path / "test_export.json")
        db.export_to_json(output_file)

        # Verify file exists
        assert os.path.exists(output_file)

        # Verify content
        import json
        with open(output_file, "r") as f:
            data = json.load(f)
            assert len(data) == 3
            assert data[0]["title"] == sample_articles[0]["title"]


import os


class TestArticleSeverityColumn:
    """Severity is stored with the analysis so it can be filtered/paginated in SQL."""

    @pytest.fixture
    def db(self, mock_config):
        with patch('database.Config', mock_config):
            with patch('database.logger'):
                yield Database(db_file=mock_config.DATABASE_FILE)

    CRITICAL = "ALERT: Critical CVSS 9.8 actively exploited ransomware zero-day"
    LOW = "ALERT: Low severity informational note, no impact reported"

    def _severity_of(self, db, link):
        with sqlite3.connect(db.db_file) as conn:
            row = conn.execute(
                "SELECT severity FROM articles WHERE link = ?", (link,)).fetchone()
        return row[0] if row else None

    def test_column_and_index_exist(self, db):
        with sqlite3.connect(db.db_file) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(articles)")}
            assert "severity" in cols
            idx = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_articles_severity'")}
            assert idx == {"idx_articles_severity"}

    def test_analysis_write_fills_severity(self, db):
        db.add_article("Src", "Title", "content " * 20, "https://x.test/1", "2026-11-01")
        assert self._severity_of(db, "https://x.test/1") is None
        db.set_article_analysis("https://x.test/1", self.CRITICAL)
        assert self._severity_of(db, "https://x.test/1") == "critical"

    def test_article_without_analysis_stays_null(self, db):
        db.add_article("Src", "Title", "content " * 20, "https://x.test/2", "2026-11-02")
        assert self._severity_of(db, "https://x.test/2") is None

    def test_tag_change_resyncs_severity(self, db):
        from export_utils import detect_severity_with_ai
        db.add_article("Src", "Title", "content " * 20, "https://x.test/3", "2026-11-03")
        db.set_article_analysis("https://x.test/3", self.LOW)
        article_id = db.get_article_id_by_link("https://x.test/3")
        db.set_article_tags(article_id, ["APT", "Supply chain attack", "Critical vulnerability"])
        expected = detect_severity_with_ai(self.LOW, "Title",
                                           ["APT", "Supply chain attack", "Critical vulnerability"])
        assert self._severity_of(db, "https://x.test/3") == expected

    def test_backfill_fills_legacy_rows_then_noops(self, db):
        """Rows analysed before the column existed must be filled once, then the
        migration must cost nothing on every later startup."""
        for i in range(3):
            db.add_article("Src", f"T{i}", "content " * 20, f"https://x.test/bf{i}", "2026-11-04")
            db.set_article_analysis(f"https://x.test/bf{i}", self.CRITICAL)
        with sqlite3.connect(db.db_file) as conn:
            conn.execute("UPDATE articles SET severity = NULL WHERE link LIKE '%bf%'")
            conn.commit()
        assert all(self._severity_of(db, f"https://x.test/bf{i}") is None for i in range(3))

        conn = sqlite3.connect(db.db_file)
        filled = db._backfill_missing_severity(conn.cursor())
        conn.commit()
        conn.close()
        assert filled == 3
        assert all(self._severity_of(db, f"https://x.test/bf{i}") == "critical" for i in range(3))

        conn = sqlite3.connect(db.db_file)
        assert db._backfill_missing_severity(conn.cursor()) == 0
        conn.close()

    def test_reopening_the_database_does_not_lose_severity(self, db, mock_config):
        db.add_article("Src", "Title", "content " * 20, "https://x.test/4", "2026-11-05")
        db.set_article_analysis("https://x.test/4", self.CRITICAL)
        # A real restart re-runs the migrations: they must not clobber stored data
        Database._initialized_files.discard(mock_config.DATABASE_FILE)
        reopened = Database(db_file=mock_config.DATABASE_FILE)
        assert self._severity_of(reopened, "https://x.test/4") == "critical"


class TestArticleQueries:
    """SQL-side filters, counts and single-pass pagination."""

    @pytest.fixture
    def db(self, mock_config):
        with patch('database.Config', mock_config):
            with patch('database.logger'):
                database = Database(db_file=mock_config.DATABASE_FILE)
                for i in range(12):
                    link = f"https://q.test/{i}"
                    database.add_article(
                        source=f"S{i % 2}",
                        title=f"Ransomware report {i}" if i % 2 == 0 else f"Phishing report {i}",
                        content="body " * 20,
                        link=link,
                        date=f"2026-11-{i + 1:02d}",
                    )
                    database.set_article_analysis(link, "ALERT: Critical CVSS 9.8 ransomware"
                                                  if i % 4 == 0 else "ALERT: Low informational")
                    database.set_article_tags(database.get_article_id_by_link(link),
                                              ["Ransomware"] if i % 2 == 0 else ["Phishing"])
                yield database

    def test_pagination_pages_are_disjoint_and_total_stable(self, db):
        p1, t1 = db.get_articles(limit=5, offset=0)
        p2, t2 = db.get_articles(limit=5, offset=5)
        p3, t3 = db.get_articles(limit=5, offset=10)
        assert t1 == t2 == t3 == 12
        assert (len(p1), len(p2), len(p3)) == (5, 5, 2)
        ids = [a["id"] for a in p1 + p2 + p3]
        assert len(set(ids)) == 12, "every article must appear exactly once across pages"

    def test_filters(self, db):
        assert db.get_articles(severity="critical")[1] == 3
        assert db.get_articles(search="phishing")[1] == 6
        assert db.get_articles(sources=["S1"])[1] == 6
        assert db.get_articles(tag="Ransomware")[1] == 6
        assert db.get_articles(date_from="2026-11-09")[1] == 4
        assert db.get_articles(severity="critical", search="ransomware")[1] == 3

    def test_like_wildcards_cannot_broaden_a_filter(self, db):
        assert db.get_articles(search="%")[1] == 0
        assert db.get_articles(tag="%")[1] == 0
        assert db.get_articles(search="_")[1] == 0

    def test_sql_quote_in_input_is_harmless(self, db):
        articles, total = db.get_articles(search="'; DROP TABLE articles; --")
        assert (articles, total) == ([], 0)
        assert db.get_all_articles().__len__() == 12

    def test_count_and_severity_helpers_agree_with_rows(self, db):
        assert db.count_articles() == 12
        assert db.count_articles(severity="critical") == 3
        counts = db.get_severity_counts()
        assert sum(counts.values()) == 12
        # The helper takes no severity argument on purpose: badges must stay
        # comparable while a severity filter is applied.
        assert "severity" not in db.get_severity_counts.__code__.co_varnames
        assert db.get_severity_counts(tag="Ransomware") == {"critical": 3, "low": 3}
        assert sum(db.get_source_counts().values()) == 12
        totals = db.get_article_totals(today="2026-11-01", week_start="2026-11-08")
        assert totals["total_articles"] == 12
        assert totals["articles_today"] == 1
        assert totals["articles_this_week"] == 5
        assert totals["critical_articles"] == 3

    def test_recent_article_tags_read_the_stored_json(self, db):
        rows = db.get_recent_article_tags(limit=12)
        assert len(rows) == 12
        assert all(r["tags"] for r in rows)
        assert {"id", "date", "tags"} <= set(rows[0])

    def test_totals_count_pending_and_stalled_analyses(self, db):
        """The recovery loop needs to be observable: waiting vs out of retries."""
        from database import AnalysisRetryPolicy
        base = db.get_article_totals(today="2026-11-01", week_start="2026-11-08")
        assert base["pending_analysis_articles"] == 0
        assert base["stalled_analysis_articles"] == 0

        db.add_article("S0", "Waiting article", "body " * 20, "https://q.test/pending", "2026-11-13")
        counts = db.get_article_totals()
        assert counts["pending_analysis_articles"] == 1
        assert counts["stalled_analysis_articles"] == 0

        # A row that exhausted the retries is reported separately
        with sqlite3.connect(db.db_file) as conn:
            conn.execute("UPDATE articles SET analysis_retry_count = ? WHERE link = ?",
                         (AnalysisRetryPolicy.MAX_RETRIES, "https://q.test/pending"))
            conn.commit()
        counts = db.get_article_totals()
        assert counts["pending_analysis_articles"] == 1
        assert counts["stalled_analysis_articles"] == 1

    def test_placeholder_analysis_counts_as_pending(self, db):
        """Legacy fabricated summaries must show up in the backlog, not hide."""
        with sqlite3.connect(db.db_file) as conn:
            conn.execute("UPDATE articles SET analysis = ? WHERE id = (SELECT MIN(id) FROM articles)",
                         ("[Pending analysis - 3492 chars of content available]",))
            conn.commit()
        assert db.get_article_totals()["pending_analysis_articles"] == 1


class TestAnalysisRetryPolicy:
    """A transient AI failure must not abandon an article forever."""

    @pytest.fixture
    def db(self, mock_config):
        with patch('database.Config', mock_config):
            with patch('database.logger'):
                yield Database(db_file=mock_config.DATABASE_FILE)

    def _seed(self, db, link="https://retry.test/1"):
        db.add_article("Src", "Ransomware title", "content " * 40, link, "2026-11-01")
        return link

    def _set_state(self, db, link, analysis, retries, attempted_seconds_ago=None):
        """last_analysis_attempt is stored in UTC (CURRENT_TIMESTAMP), so compute
        the backoff reference in UTC too."""
        from datetime import datetime, timedelta, timezone
        attempt = None
        if attempted_seconds_ago is not None:
            attempt = (datetime.now(timezone.utc) - timedelta(seconds=attempted_seconds_ago)
                       ).strftime("%Y-%m-%d %H:%M:%S")
        with sqlite3.connect(db.db_file) as conn:
            conn.execute(
                "UPDATE articles SET analysis = ?, analysis_retry_count = ?, "
                "last_analysis_attempt = ? WHERE link = ?",
                (analysis, retries, attempt, link),
            )
            conn.commit()

    def test_row_stuck_at_the_old_ceiling_is_queued_again(self, db):
        """5 attempts used to be terminal: rows frozen at 5 never got analysed."""
        link = self._seed(db)
        self._set_state(db, link, None, 5)
        claimed = db.get_articles_needing_analysis(limit=10)
        assert [a["link"] for a in claimed] == [link]
        # the claim is atomic: a second call must not hand out the same row twice
        assert db.get_articles_needing_analysis(limit=10) == []

    def test_row_at_the_new_ceiling_is_skipped(self, db):
        link = self._seed(db)
        self._set_state(db, link, None, 60)
        assert db.get_articles_needing_analysis(limit=10) == []

    def test_backoff_delay_is_capped_not_exploding(self, db):
        link = self._seed(db)
        # retry 20 would mean ~40h with the quadratic curve; the cap is 12h
        self._set_state(db, link, None, 20, attempted_seconds_ago=3600)
        assert db.get_articles_needing_analysis(limit=10) == [], "still inside the 12h backoff"
        self._set_state(db, link, None, 20, attempted_seconds_ago=13 * 3600)
        assert len(db.get_articles_needing_analysis(limit=10)) == 1

    def test_freshly_analysed_article_is_not_queued(self, db):
        link = self._seed(db)
        db.set_article_analysis(link, "ALERT: Critical CVSS 9.8 ransomware")
        assert db.get_articles_needing_analysis(limit=10) == []

    def test_startup_migration_clears_fabricated_analysis(self, mock_config):
        """The placeholder this API used to store must be reset, not displayed."""
        with patch('database.Config', mock_config):
            with patch('database.logger'):
                db = Database(db_file=mock_config.DATABASE_FILE)
                link = self._seed(db, "https://retry.test/legacy")
                with sqlite3.connect(db.db_file) as conn:
                    conn.execute(
                        "UPDATE articles SET analysis = ?, severity = 'medium', "
                        "analysis_retry_count = 5 WHERE link = ?",
                        ("[Pending analysis - 3492 chars of content available]", link))
                    conn.commit()

                # Simulate a restart: Database memoizes which files already ran
                # their migrations in this process (Database._initialized_files).
                Database._initialized_files.discard(mock_config.DATABASE_FILE)
                Database(db_file=mock_config.DATABASE_FILE)

                with sqlite3.connect(db.db_file) as conn:
                    row = conn.execute(
                        "SELECT analysis, severity, analysis_retry_count FROM articles "
                        "WHERE link = ?", (link,)).fetchone()
        assert row[0] is None, "fabricated analysis must be cleared"
        assert row[1] is None, "the severity derived from it must not survive"
        assert row[2] == 0, "the give-up counter must be reset so the row is retried"
