"""Pydantic models for API responses."""
from datetime import datetime
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field



class ArticleBase(BaseModel):
    """Base model for articles and alerts."""

    id: int
    source: str
    title: str
    link: str
    date: str
    analysis: Optional[str] = None
    severity: str = Field(default="medium", description="Alert severity level")
    tags: List[str] = Field(default_factory=list, description="Security tags extracted from content")

    class Config:
        from_attributes = True


class ArticleResponse(ArticleBase):
    """Response model for articles."""

    content: str
    processed_for_daily: bool



class TopicSource(BaseModel):
    """Model for a related article from the same trending topic."""
    source: str
    title: str
    link: str
    date: str


class AlertResponse(ArticleBase):
    """Response model for alerts (latest articles with analysis)."""

    timestamp: datetime = Field(default_factory=datetime.now)
    topic_sources: List[TopicSource] = Field(default_factory=list, description="Related articles from same trending topic")
    analysis_pending: bool = Field(
        default=False,
        description="True when the AI analysis has not run yet: analysis is then null "
                    "instead of a placeholder pretending to be a summary"
    )


class ReportResponse(BaseModel):
    """Response model for synthesis reports."""

    id: Optional[int] = None
    report_content: str
    articles_count: int
    generated_date: datetime
    timestamp: datetime = Field(default_factory=datetime.now)
    report_id: str = Field(default="", description="Cache key for download")


class ReportTOCItem(BaseModel):
    """Table of contents item for reports."""

    level: int
    text: str
    anchor: str


class ReportWithTOC(BaseModel):
    """Report with generated table of contents."""

    report: ReportResponse
    table_of_contents: List[ReportTOCItem] = Field(default_factory=list)


class StatisticsResponse(BaseModel):
    """Response model for statistics."""

    total_articles: int
    articles_today: int
    articles_this_week: int
    sources_count: int
    articles_by_source: Dict[str, int]
    articles_by_date: Dict[str, int]
    processed_articles: int
    unprocessed_articles: int
    cache_hit_rate: float = Field(description="Percentage of API calls saved by cache")
    api_calls_made: int
    api_calls_saved: int
    severity_counts: Dict[str, int] = Field(
        default_factory=dict,
        description="Stored alert count per severity, for the dashboard distribution"
    )
    pending_analysis_articles: int = Field(
        default=0,
        description="Articles with no AI analysis yet, waiting for the retry loop"
    )
    stalled_analysis_articles: int = Field(
        default=0,
        description="Articles that exhausted the analysis retries (need manual re-analysis)"
    )


class CacheStatsResponse(BaseModel):
    """Response model for cache statistics."""

    total_entries: int
    analysis_cache_size: int
    synthesis_cache_size: int
    oldest_entry_age_days: float
    cache_hit_rate: float
    disk_usage_mb: float


class SystemStatusResponse(BaseModel):
    """Response model for system status."""

    status: str = "operational"
    uptime_seconds: float
    last_update: str
    database_size_mb: float
    cache: CacheStatsResponse
    api_quota_remaining: int
    api_quota_total: int = 5
    api_quota_reset_in_seconds: int



class TrendingTagInfo(BaseModel):
    """Model for information about a trending tag."""
    count: int
    # Add other fields if known, e.g., 'articles': List[str]


class FilterStats(BaseModel):
    """Statistics about filtering and deduplication."""

    total_articles_in_db: int = Field(description="Total articles in database")
    articles_after_filter: int = Field(description="Articles after relevance filtering")
    filtered_out: int = Field(description="Articles removed by relevance filter")
    articles_after_dedup: int = Field(description="Articles after deduplication")
    duplicates_grouped: int = Field(description="Duplicate articles grouped")
    trending_tags: Dict[str, TrendingTagInfo] = Field(description="Top trending security tags with counts")
    severity_counts: Dict[str, int] = Field(
        default_factory=dict,
        description="Alert count per severity across the whole filtered set, not just this page"
    )


class AlertsListResponse(BaseModel):
    """Response model for alerts list."""

    alerts: List[AlertResponse]
    total_count: int
    limit: int
    offset: int
    filter_stats: Optional[FilterStats] = None


class ArticlesListResponse(BaseModel):
    """Response model for articles list."""

    articles: List[ArticleResponse]
    total_count: int
    limit: int
    offset: int


class ReportsListResponse(BaseModel):
    """Response model for reports list."""

    reports: List[ReportResponse]
    total_count: int


class ErrorResponse(BaseModel):
    """Response model for errors."""

    error: str
    detail: Optional[str] = None
    timestamp: datetime = Field(default_factory=datetime.now)


class TagSuggestionResponse(BaseModel):
    """Response model for a suggested tag."""

    id: int
    tag: str
    category: Optional[str] = None
    first_seen: str
    last_seen: str
    article_count: int
    sample_articles: List[str] = Field(default_factory=list)
    article_ids: List[int] = Field(default_factory=list, description="Article IDs that suggested this tag")
    status: str = "pending"


class TagSuggestionsListResponse(BaseModel):
    """Response model for list of suggested tags."""

    suggestions: List[TagSuggestionResponse]
    total_count: int


class TagApprovalRequest(BaseModel):
    """Request to approve a suggested tag."""

    category: Optional[str] = Field(None, description="Category to assign the tag to (e.g., 'Threat_Actors')")
