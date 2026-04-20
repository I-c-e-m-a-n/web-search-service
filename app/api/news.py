# ---------------------------------------------------------------------------
# api/news.py — POST /v1/search/news  (canonical)
#               POST /v1/news            (back-compat alias)
# ---------------------------------------------------------------------------
from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.config import get_settings
from app.models.common import NormalizedResult, SearchEnvelope
from app.models.news import NewsSearchRequest
from app.services.search_service import SearchService

router = APIRouter(tags=["Search"])

_service: SearchService | None = None

# OpenAPI request body examples
_NEWS_EXAMPLES = {
    "basic": {
        "summary": "Latest news on a topic",
        "value": {"query": "artificial intelligence breakthroughs"},
    },
    "recent_with_source_filter": {
        "summary": "Recent news, blocked tabloids",
        "value": {
            "query": "US election 2024",
            "time_range": "week",
            "max_results": 15,
            "blocked_domains": ["dailymail.co.uk", "thesun.co.uk"],
            "language": "en",
        },
    },
    "trusted_sources_only": {
        "summary": "Allowlist to trusted outlets",
        "value": {
            "query": "federal reserve interest rates",
            "domain_allowlist": ["reuters.com", "apnews.com", "bbc.com"],
            "max_results": 10,
        },
    },
}


def get_news_service() -> SearchService:
    global _service
    if _service is None:
        _service = SearchService.from_registry(settings=get_settings())
    return _service


def reset_news_service() -> None:
    """Reset the global SearchService singleton (useful for testing)."""
    global _service
    _service = None


@router.post(
    "/v1/search/news",
    response_model=SearchEnvelope[list[NormalizedResult]],
    summary="News search",
    description=(
        "Search for recent news articles using the NEWS vertical.  "
        "Providers that declare `NEWS` capability are preferred; others fall back "
        "in the configured preference order.  "
        "`thumbnail_url` carries the article image; `source` carries the publisher.  "
        "Use `domain_allowlist` / `blocked_domains` to restrict by outlet."
    ),
    openapi_extra={"requestBody": {"content": {"application/json": {"examples": _NEWS_EXAMPLES}}}},
)
async def search_news(body: NewsSearchRequest, request: Request) -> SearchEnvelope:
    request_id = getattr(request.state, "request_id", "unknown")
    service = get_news_service()
    return await service.execute_news(body, request_id=request_id)


@router.post(
    "/v1/news",
    response_model=SearchEnvelope[list[NormalizedResult]],
    summary="News search (legacy path)",
    description="Alias for `POST /v1/search/news`.  Use `/v1/search/news` for new integrations.",
    include_in_schema=True,
)
async def news_search(body: NewsSearchRequest, request: Request) -> SearchEnvelope:
    request_id = getattr(request.state, "request_id", "unknown")
    service = get_news_service()
    return await service.execute_news(body, request_id=request_id)
