"""Article search and listing API routes."""
from typing import Optional
from fastapi import APIRouter, Query, HTTPException

from database import Database
from cache import get_cache
from logging_config import logger
from utils import get_stored_analysis
from .models import ArticlesListResponse, ArticleResponse

router = APIRouter(prefix="/api", tags=["articles"])

db = Database()
cache = get_cache()


def _article_tags(article: dict, db: Database) -> list:
    """Tags for an article: parse the already-loaded tags_json column first,
    falling back to a targeted query (avoids an N+1 SELECT per article)."""
    raw = article.get("tags_json")
    if raw:
        try:
            import json
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return parsed
        except (ValueError, TypeError):
            pass
    return db.get_article_tags(article.get("id", 0)) or []


@router.get("/articles", response_model=ArticlesListResponse)
def search_articles(
    search: Optional[str] = Query(None),
    source: Optional[str] = Query(None, description="Comma-separated list of sources"),
    tag: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    severity: Optional[str] = Query(None, description="critical, high, medium or low"),
    limit: int = Query(20, ge=1, le=10000),
    offset: int = Query(0, ge=0),
) -> ArticlesListResponse:
    """
    Search and filter articles.

    Args:
        search: Search term in title, analysis or content
        source: Filter by source(s) (comma-separated for multiple)
        tag: Filter by tag (case-insensitive partial match)
        date_from: Start date (YYYY-MM-DD)
        date_to: End date (YYYY-MM-DD)
        severity: Filter by stored severity (critical/high/medium/low)
        limit: Number of articles to return (max 10000)
        offset: Number of articles to skip

    Returns:
        Filtered list of articles
    """
    try:
        # Filters, ordering and the page window are applied by the database:
        # this endpoint used to load the whole articles table and filter it in
        # Python on every call (the dashboard polled it every 30s).
        source_list = (
            [s.strip() for s in source.split(",") if s.strip()] if source else None
        )
        articles, total_count = db.get_articles(
            search=search,
            sources=source_list,
            tag=tag,
            severity=severity,
            date_from=date_from,
            date_to=date_to,
            limit=limit,
            offset=offset,
        )

        article_responses = []
        for article in articles:
            analysis = get_stored_analysis(article) or cache.get_analysis(
                article.get("title", ""), article.get("content", "")
            )
            tags = _article_tags(article, db)
            article_responses.append(ArticleResponse(
                id=article.get("id", 0),
                source=article.get("source", "Unknown"),
                title=article.get("title", ""),
                content=article.get("content", ""),
                link=article.get("link", ""),
                date=article.get("date", ""),
                analysis=analysis,
                processed_for_daily=article.get("processed_for_daily", False),
                # Stored with the analysis now; the old fallback made every row
                # of the history read "medium" because the column did not exist.
                severity=article.get("severity") or "medium",
                tags=tags,
            ))

        return ArticlesListResponse(
            articles=article_responses,
            total_count=total_count,
            limit=limit,
            offset=offset,
        )

    except Exception as e:
        logger.error(f"Error searching articles: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")
