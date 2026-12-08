"""Alerts/articles endpoints: SQL-side filters, honest totals, real pagination.

Regression guards for two bugs found while redesigning the dashboard:
  * /api/alerts paginated in SQL *and* sliced again in Python, so any page
    after the first one came back empty;
  * total_count was the length of the current page, so the dashboard could
    never show more than one page and the severity badges counted the page
    instead of the filtered set.
"""
import csv
import json

import pytest
from fastapi.testclient import TestClient

import database as database_module
import server as server_module
import api.alerts as api_alerts
import api.articles as api_articles
import api.system as api_system
from config import Config
from database import Database

TEST_KEY = "test-machine-key"

CRITICAL = "ALERT: Critical vulnerability CVSS 9.8, actively exploited ransomware zero-day"
HIGH = "ALERT: High severity active exploitation of a vulnerability in the wild"
LOW = "ALERT: Low severity informational note, no impact reported"


def seed_articles(db, count=25):
    """Articles with a mix of severities, sources, tags and dates."""
    for i in range(count):
        link = f"https://tests.test/article-{i}"
        db.add_article(
            source=f"S{i % 3}",
            title="Ransomware title " + str(i) if i % 2 == 0 else "Phishing title " + str(i),
            content=("body " * 40) + (f"keyword{i}" if i % 7 == 0 else ""),
            link=link,
            date=f"2026-11-{(i % 28) + 1:02d}",
        )
        db.set_article_analysis(link, CRITICAL if i % 5 == 0 else (HIGH if i % 3 == 0 else LOW))
        db.set_article_tags(db.get_article_id_by_link(link),
                            ["Ransomware"] if i % 2 == 0 else ["Phishing"])
    return db


@pytest.fixture
def seeded_db(temp_db):
    return seed_articles(Database(db_file=temp_db))


@pytest.fixture
def client(seeded_db, monkeypatch):
    """Authenticated client (machine key) on the seeded temp database."""
    monkeypatch.setattr(server_module, "_auth_db", seeded_db)
    monkeypatch.setattr(api_alerts, "db", seeded_db)
    monkeypatch.setattr(api_articles, "db", seeded_db)
    monkeypatch.setattr(api_system, "db", seeded_db)
    # utils.get_article_tags_with_fallback builds its own Database() when the
    # caller forgets to pass one: never let a test touch the real file.
    monkeypatch.setattr(database_module, "Database", lambda db_file=None: seeded_db)
    monkeypatch.setattr(server_module, "API_KEY", TEST_KEY, raising=False)
    monkeypatch.setattr(Config, "SECURE_COOKIES", False, raising=False)
    return TestClient(server_module.app)


KEYS = {"X-API-Key": TEST_KEY}


def get_alerts(client, **params):
    resp = client.get("/api/alerts", params=params, headers=KEYS)
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestPaginationIsHonest:
    def test_total_count_is_the_whole_filtered_set(self, client):
        data = get_alerts(client, limit=10, offset=0)
        assert len(data["alerts"]) == 10
        assert data["total_count"] == 25, "total_count must not be the page size"

    def test_second_page_is_not_empty_and_disjoint(self, client):
        p1 = {a["id"] for a in get_alerts(client, limit=10, offset=0)["alerts"]}
        p2 = {a["id"] for a in get_alerts(client, limit=10, offset=10)["alerts"]}
        p3 = {a["id"] for a in get_alerts(client, limit=10, offset=20)["alerts"]}
        assert len(p2) == 10, "page 2 used to come back empty (double slicing)"
        assert len(p3) == 5
        assert not (p1 & p2) and not (p2 & p3), "pages must not overlap"

    def test_total_is_stable_across_pages(self, client):
        totals = [get_alerts(client, limit=7, offset=o)["total_count"]
                  for o in (0, 7, 14, 21)]
        assert set(totals) == {25}

    def test_pages_together_cover_every_alert(self, client):
        seen = set()
        for offset in range(0, 25, 6):
            seen |= {a["id"] for a in get_alerts(client, limit=6, offset=offset)["alerts"]}
        assert len(seen) == 25

    def test_last_page_partial_and_beyond_is_empty(self, client):
        assert len(get_alerts(client, limit=20, offset=20)["alerts"]) == 5
        assert get_alerts(client, limit=20, offset=200)["alerts"] == []
        assert get_alerts(client, limit=20, offset=200)["total_count"] == 25

    def test_bounds_are_validated(self, client):
        assert client.get("/api/alerts", params={"limit": 0}, headers=KEYS).status_code == 422
        assert client.get("/api/alerts", params={"offset": -1}, headers=KEYS).status_code == 422


class TestSeverityFilter:
    def test_stored_severity_is_populated(self, client):
        counts = get_alerts(client)["filter_stats"]["severity_counts"]
        assert counts, "severity must be stored, not recomputed per request"
        assert sum(counts.values()) == 25

    def test_filter_returns_only_that_severity(self, client):
        counts = get_alerts(client)["filter_stats"]["severity_counts"]
        for severity, expected in counts.items():
            data = get_alerts(client, severity=severity, limit=50)
            assert {a["severity"] for a in data["alerts"]} == {severity}
            assert data["total_count"] == expected, "badge count vs filtered total"

    def test_badge_counts_ignore_the_severity_filter(self, client):
        """Switching severity must not make the other badges collapse to zero."""
        plain = get_alerts(client)["filter_stats"]["severity_counts"]
        critical = get_alerts(client, severity="critical")["filter_stats"]["severity_counts"]
        assert plain == critical

    def test_unknown_severity_returns_nothing(self, client):
        data = get_alerts(client, severity="apocalyptic")
        assert data["alerts"] == [] and data["total_count"] == 0


class TestOtherFilters:
    def test_search_on_title(self, client):
        data = get_alerts(client, search="Phishing", limit=50)
        assert data["total_count"] == 12
        assert all("phishing" in a["title"].lower() for a in data["alerts"])

    def test_search_is_case_insensitive(self, client):
        assert (get_alerts(client, search="RANSOMWARE")["total_count"]
                == get_alerts(client, search="ransomware")["total_count"])

    def test_search_reaches_the_analysis_text(self, client):
        # "informational" only appears in the LOW analysis body, never in a title
        data = get_alerts(client, search="informational", limit=50)
        assert data["total_count"] > 0
        assert all("informational" in a["analysis"].lower() for a in data["alerts"])

    def test_tag_filter(self, client):
        data = get_alerts(client, tag="Ransomware", limit=50)
        assert data["total_count"] == 13
        assert all("Ransomware" in a["tags"] for a in data["alerts"])

    def test_source_filter_accepts_a_list(self, client):
        data = get_alerts(client, source="S0,S1", limit=50)
        assert {a["source"] for a in data["alerts"]} <= {"S0", "S1"}
        assert data["total_count"] == sum(
            1 for i in range(25) if f"S{i % 3}" in ("S0", "S1"))

    def test_date_range(self, client):
        data = get_alerts(client, date_from="2026-11-10", date_to="2026-11-15", limit=50)
        assert all("2026-11-10" <= a["date"] <= "2026-11-15" for a in data["alerts"])
        assert 0 < data["total_count"] < 25

    def test_filters_combine(self, client):
        data = get_alerts(client, severity="critical", tag="Ransomware",
                          search="title", limit=50)
        for alert in data["alerts"]:
            assert alert["severity"] == "critical"
            assert "Ransomware" in alert["tags"]
            assert "title" in alert["title"].lower()
        assert data["total_count"] == len(data["alerts"])

    def test_like_wildcards_are_literal_not_wildcards(self, client):
        """'%' must not match everything (SQL LIKE injection through a filter)."""
        assert get_alerts(client, search="%")["total_count"] == 0
        assert get_alerts(client, tag="_")["total_count"] == 0

    def test_filters_narrow_the_pagination_too(self, client):
        """offset/limit must page over the filtered set, not over everything."""
        filtered = get_alerts(client, tag="Phishing", limit=100)
        assert filtered["total_count"] == 12
        first_ids = {a["id"] for a in filtered["alerts"][:4]}

        page = get_alerts(client, tag="Phishing", limit=4, offset=4)
        assert page["total_count"] == 12, "total must stay the filtered count"
        assert len(page["alerts"]) == 4
        assert all("Phishing" in a["tags"] for a in page["alerts"])
        assert not ({a["id"] for a in page["alerts"]} & first_ids)

        tail = get_alerts(client, tag="Phishing", limit=4, offset=8)
        assert len(tail["alerts"]) == 4
        everything = {a["id"] for a in filtered["alerts"]}
        assert {a["id"] for a in page["alerts"]} | {a["id"] for a in tail["alerts"]} | first_ids == everything


class TestTrendingOrdering:
    def test_trending_topic_articles_come_first(self, client, seeded_db):
        all_articles, _ = seeded_db.get_articles(limit=100)
        by_date = sorted(all_articles, key=lambda a: a["date"])
        oldest_ids = {a["id"] for a in by_date[:3]}
        newest_ids = {a["id"] for a in by_date[-3:]}

        # Group the three oldest articles in one topic: chronology alone would
        # show the newest ones first, the trending rule must float them up.
        with seeded_db._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("INSERT INTO topics (main_title, latest_article_date) VALUES (?, ?)",
                        ("Big campaign", "2026-12-25"))
            topic_id = cur.execute(
                "SELECT id FROM topics WHERE main_title = 'Big campaign'").fetchone()[0]
            for article_id in oldest_ids:
                cur.execute("INSERT INTO article_topics (article_id, topic_id) VALUES (?, ?)",
                            (article_id, topic_id))
            conn.commit()

        data = get_alerts(client, limit=3, offset=0)
        assert {a["id"] for a in data["alerts"]} == oldest_ids, \
            "articles of a trending topic must lead the first page"
        # Sanity: without the trending join the newest articles would lead
        assert newest_ids & oldest_ids == set()
        # Related sources from the same topic are exposed on the list rows
        assert any(a["topic_sources"] for a in data["alerts"])

    def test_trending_tag_is_added(self, client, seeded_db):
        with seeded_db._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("INSERT INTO topics (main_title, latest_article_date) VALUES (?, ?)",
                        ("Another campaign", "2026-12-26"))
            topic_id = cur.execute("SELECT id FROM topics WHERE main_title = 'Another campaign'"
                                   ).fetchone()[0]
            ids = [row[0] for row in cur.execute(
                "SELECT id FROM articles ORDER BY date DESC LIMIT 3").fetchall()]
            for article_id in ids:
                cur.execute("INSERT INTO article_topics (article_id, topic_id) VALUES (?, ?)",
                            (article_id, topic_id))
            conn.commit()
        data = get_alerts(client, limit=10, offset=0)
        assert any("#Trending" in a["tags"] for a in data["alerts"])


class TestAlertDetail:
    def test_detail_carries_severity_tags_and_topic_sources(self, client, seeded_db):
        alert_id = get_alerts(client, limit=1)["alerts"][0]["id"]
        with seeded_db._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("INSERT INTO topics (main_title, latest_article_date) VALUES (?, ?)",
                        ("Detail campaign", "2026-12-27"))
            topic_id = cur.execute("SELECT id FROM topics WHERE main_title = 'Detail campaign'"
                                   ).fetchone()[0]
            for sibling in cur.execute(
                    "SELECT id FROM articles WHERE id != ? ORDER BY date DESC LIMIT 3",
                    (alert_id,)).fetchall():
                cur.execute("INSERT INTO article_topics (article_id, topic_id) VALUES (?, ?)",
                            (sibling[0], topic_id))
            cur.execute("INSERT INTO article_topics (article_id, topic_id) VALUES (?, ?)",
                        (alert_id, topic_id))
            conn.commit()

        resp = client.get(f"/api/alerts/{alert_id}", headers=KEYS)
        assert resp.status_code == 200, resp.text
        detail = resp.json()
        assert detail["severity"] in ("critical", "high", "medium", "low")
        assert detail["tags"]
        # One request must be enough for the detail panel
        assert len(detail["topic_sources"]) == 3
        assert {"source", "title", "link"} <= set(detail["topic_sources"][0])

    def test_unknown_alert_is_404(self, client):
        assert client.get("/api/alerts/999999", headers=KEYS).status_code == 404


class TestArticlesHistory:
    def test_total_count_and_pages(self, client):
        resp = client.get("/api/articles", params={"limit": 10, "offset": 0}, headers=KEYS)
        body = resp.json()
        assert resp.status_code == 200
        assert len(body["articles"]) == 10 and body["total_count"] == 25

        page2 = client.get("/api/articles", params={"limit": 10, "offset": 10},
                           headers=KEYS).json()
        assert len(page2["articles"]) == 10
        assert not ({a["id"] for a in body["articles"]}
                    & {a["id"] for a in page2["articles"]})

    def test_severity_is_real_not_always_medium(self, client):
        """The history used to report 'medium' for every row: the column was
        simply absent from the database."""
        rows = client.get("/api/articles", params={"limit": 50}, headers=KEYS).json()["articles"]
        severities = {a["severity"] for a in rows}
        assert severities != {"medium"}
        assert severities <= {"critical", "high", "medium", "low"}

    def test_severity_filter(self, client):
        body = client.get("/api/articles", params={"severity": "critical", "limit": 50},
                          headers=KEYS).json()
        assert body["articles"]
        assert all(a["severity"] == "critical" for a in body["articles"])

    def test_search_and_tag(self, client):
        assert (client.get("/api/articles", params={"search": "phishing"}, headers=KEYS)
                .json()["total_count"] == 12)
        body = client.get("/api/articles", params={"tag": "Ransomware", "limit": 50},
                          headers=KEYS).json()
        assert body["total_count"] == 13
        assert all("Ransomware" in a["tags"] for a in body["articles"])


class TestStatsSeverity:
    def test_stats_expose_severity_counts(self, client):
        body = client.get("/api/stats", headers=KEYS).json()
        assert body["severity_counts"]
        assert sum(body["severity_counts"].values()) == 25
        assert body["total_articles"] == 25
        assert body["articles_by_source"] and body["articles_by_date"]

    def test_stats_counts_agree_with_alerts_filter(self, client):
        stats = client.get("/api/stats", headers=KEYS).json()["severity_counts"]
        for severity, count in stats.items():
            assert get_alerts(client, severity=severity, limit=100)["total_count"] == count

    def test_stats_expose_the_analysis_backlog(self, client, seeded_db):
        """So the recovery loop's backlog is visible without querying SQLite."""
        body = client.get("/api/stats", headers=KEYS).json()
        assert body["pending_analysis_articles"] == 0
        assert body["stalled_analysis_articles"] == 0

        seeded_db.add_article("S0", "Unanalysed", "body " * 30,
                              "https://tests.test/backlog", "2026-12-08")
        body = client.get("/api/stats", headers=KEYS).json()
        assert body["pending_analysis_articles"] == 1


class TestAlertsExport:
    """The dashboard tells users the export follows the active filters."""

    def _csv(self, client, **params):
        resp = client.get("/api/export/alerts",
                          params={"format": "csv", **params}, headers=KEYS)
        assert resp.status_code == 200, resp.text
        return [line for line in resp.text.splitlines() if line.strip()]

    def test_severity_filter_is_applied(self, client):
        lines = self._csv(client, severity="critical", limit=100)
        header = lines[0].split(",")
        severity_col = [c.strip('"') for c in header].index("severity")
        rows = [line for line in lines[1:]]
        assert rows, "expected at least one exported row"
        severities = {next(csv.reader([row]))[severity_col] for row in rows}
        assert severities == {"critical"}

    def test_search_filter_is_applied(self, client):
        lines = self._csv(client, search="Phishing", limit=100)
        titles = [next(csv.reader([line]))[1] for line in lines[1:]]
        assert titles
        assert all("phishing" in t.lower() for t in titles)

    def test_tag_filter_is_applied(self, client):
        lines = self._csv(client, tag="Ransomware", limit=100)
        tags_col = [c.strip('"') for c in lines[0].split(",")].index("tags")
        for line in lines[1:]:
            assert "Ransomware" in next(csv.reader([line]))[tags_col]

    def test_limit_still_bounds_the_export(self, client):
        assert len(self._csv(client, limit=5)) - 1 == 5

    def test_markdown_export_still_works(self, client):
        resp = client.get("/api/export/alerts", params={"severity": "critical"}, headers=KEYS)
        assert resp.status_code == 200
        assert "filename=" in resp.headers.get("content-disposition", "")

    def test_export_requires_a_principal(self, client):
        assert client.get("/api/export/alerts").status_code == 401


class TestPendingAnalysis:
    """An unanalysed article must be reported as pending, not given a fake summary."""

    def add_pending(self, db, link="https://tests.test/unanalysed", title="New ransomware TTP report"):
        db.add_article(source="S0", title=title, content=("detail " * 600), link=link,
                       date="2026-12-08")
        return db.get_article_id_by_link(link)

    def test_no_fabricated_summary_in_the_payload(self, client, seeded_db):
        self.add_pending(seeded_db)
        data = get_alerts(client, limit=100)
        payload = json.dumps(data)
        assert "Pending analysis" not in payload
        assert "chars of content available" not in payload

    def test_pending_flag_and_null_analysis(self, client, seeded_db):
        article_id = self.add_pending(seeded_db)
        row = next(a for a in get_alerts(client, limit=100)["alerts"] if a["id"] == article_id)
        assert row["analysis"] is None
        assert row["analysis_pending"] is True

    def test_analysed_rows_are_not_marked_pending(self, client):
        rows = get_alerts(client, limit=100)["alerts"]
        assert rows
        assert all(not r["analysis_pending"] for r in rows)
        assert all(r["analysis"] for r in rows)

    def test_provisional_severity_is_not_persisted(self, client, seeded_db):
        """Severity derived without an analysis must stay provisional: freezing it
        would prevent a real analysis from correcting it later."""
        article_id = self.add_pending(seeded_db, link="https://tests.test/nosev")
        row = next(a for a in get_alerts(client, limit=100)["alerts"] if a["id"] == article_id)
        assert row["severity"] in ("critical", "high", "medium", "low")
        stored, _ = seeded_db.get_articles(article_id=article_id)
        assert stored[0]["severity"] is None

    def test_detail_endpoint_reports_pending_too(self, client, seeded_db):
        article_id = self.add_pending(seeded_db, link="https://tests.test/detail-pending")
        resp = client.get(f"/api/alerts/{article_id}", headers=KEYS)
        assert resp.status_code == 200
        body = resp.json()
        assert body["analysis"] is None and body["analysis_pending"] is True

    def test_legacy_placeholder_row_counts_as_pending(self, client, seeded_db):
        """Rows where the old placeholder got stored in the analysis column."""
        article_id = self.add_pending(seeded_db, link="https://tests.test/legacy")
        with seeded_db._get_connection() as conn:
            conn.execute(
                "UPDATE articles SET analysis = '[Pending analysis - 3492 chars of content available]' "
                "WHERE id = ?", (article_id,))
            conn.commit()

        row = next(a for a in get_alerts(client, limit=100)["alerts"] if a["id"] == article_id)
        assert row["analysis"] is None, "a stored placeholder must not be served as a summary"
        assert row["analysis_pending"] is True


class TestAuthenticationStillApplies:
    def test_alerts_require_a_principal(self, client):
        assert client.get("/api/alerts").status_code == 401

    def test_articles_require_a_principal(self, client):
        assert client.get("/api/articles").status_code == 401
