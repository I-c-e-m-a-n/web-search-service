# ---------------------------------------------------------------------------
# api/search.py — POST /v1/search/web  (canonical)
#                 POST /v1/search        (back-compat alias)
# ---------------------------------------------------------------------------
from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.config import get_settings
from app.models.common import NormalizedResult, SearchEnvelope
from app.models.search import SearchRequest
from app.services.search_service import SearchService

router = APIRouter(tags=["Search"])

_service: SearchService | None = None

# OpenAPI request body examples
_WEB_EXAMPLES = {
    "basic": {
        "summary": "Simple query",
        "value": {"query": "Python async programming"},
    },
    "with_filters": {
        "summary": "With domain block and time range",
        "value": {
            "query": "climate change research",
            "max_results": 20,
            "safe_search": "moderate",
            "time_range": "month",
            "blocked_domains": ["pinterest.com", "quora.com"],
            "language": "en",
        },
    },
    "allowlist": {
        "summary": "Restrict to specific domains",
        "value": {
            "query": "machine learning tutorials",
            "domain_allowlist": ["arxiv.org", "papers.nips.cc"],
            "max_results": 10,
        },
    },
    "debug": {
        "summary": "Include raw provider payload",
        "value": {
            "query": "openai gpt-4o",
            "include_raw_provider_payload": True,
        },
    },
}


def get_search_service() -> SearchService:
    global _service
    if _service is None:
        _service = SearchService.from_registry(settings=get_settings())
    return _service


def reset_search_service() -> None:
    """Reset the global SearchService singleton (useful for testing)."""
    global _service
    _service = None


@router.post(
    "/v1/search/web",
    response_model=SearchEnvelope[list[NormalizedResult]],
    summary="Web search",
    description=(
        "Search the web.  Results are merged, deduplicated, scored, and returned "
        "as a ranked list inside a `SearchEnvelope`.  "
        "Use `domain_allowlist` / `blocked_domains` to filter by host.  "
        "Set `include_raw_provider_payload=true` to expose the upstream provider "
        "response under `debug.provider_raw`."
    ),
    openapi_extra={"requestBody": {"content": {"application/json": {"examples": _WEB_EXAMPLES}}}},
)
async def search_web(body: SearchRequest, request: Request) -> SearchEnvelope:
    request_id = getattr(request.state, "request_id", "unknown")
    service = get_search_service()
    return await service.execute(body, request_id=request_id)


@router.post(
    "/v1/search",
    response_model=SearchEnvelope[list[NormalizedResult]],
    summary="Web search (legacy path)",
    description="Alias for `POST /v1/search/web`.  Use `/v1/search/web` for new integrations.",
    include_in_schema=True,
)
async def search(body: SearchRequest, request: Request) -> SearchEnvelope:
    request_id = getattr(request.state, "request_id", "unknown")
    service = get_search_service()
    return await service.execute(body, request_id=request_id)
