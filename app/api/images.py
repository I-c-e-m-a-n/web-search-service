# ---------------------------------------------------------------------------
# api/images.py — POST /v1/search/images  (canonical)
#                 POST /v1/images            (back-compat alias)
# ---------------------------------------------------------------------------
from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.config import get_settings
from app.models.common import SearchEnvelope
from app.models.images import ImageResult, ImageSearchRequest
from app.services.search_service import SearchService

router = APIRouter(tags=["Search"])

_service: SearchService | None = None

# OpenAPI request body examples
_IMAGES_EXAMPLES = {
    "basic": {
        "summary": "Simple image search",
        "value": {"query": "sunset over mountains"},
    },
    "safe_strict": {
        "summary": "Strict safe search, limited results",
        "value": {
            "query": "children playing outdoors",
            "safe_search": "strict",
            "max_results": 20,
        },
    },
    "domain_filtered": {
        "summary": "Allowlist to stock photo sites",
        "value": {
            "query": "abstract background",
            "domain_allowlist": ["unsplash.com", "pexels.com"],
            "max_results": 12,
        },
    },
}


def get_image_service() -> SearchService:
    global _service
    if _service is None:
        _service = SearchService.from_registry(settings=get_settings())
    return _service


def reset_images_service() -> None:
    """Reset the global SearchService singleton (useful for testing)."""
    global _service
    _service = None


@router.post(
    "/v1/search/images",
    response_model=SearchEnvelope[list[ImageResult]],
    summary="Image search",
    description=(
        "Search for images using the IMAGES vertical.  "
        "Results are normalised into `ImageResult` items which extend "
        "`NormalizedResult` with `image_url`, `width`, `height`, and `format`.  "
        "No provider-specific fields appear outside `debug.provider_raw`.  "
        "Use `domain_allowlist` / `blocked_domains` to restrict by source domain."
    ),
    openapi_extra={"requestBody": {"content": {"application/json": {"examples": _IMAGES_EXAMPLES}}}},
)
async def search_images(body: ImageSearchRequest, request: Request) -> SearchEnvelope:
    request_id = getattr(request.state, "request_id", "unknown")
    service = get_image_service()
    return await service.execute_images(body, request_id=request_id)


@router.post(
    "/v1/images",
    response_model=SearchEnvelope[list[ImageResult]],
    summary="Image search (legacy path)",
    description="Alias for `POST /v1/search/images`.  Use `/v1/search/images` for new integrations.",
    include_in_schema=True,
)
async def image_search(body: ImageSearchRequest, request: Request) -> SearchEnvelope:
    request_id = getattr(request.state, "request_id", "unknown")
    service = get_image_service()
    return await service.execute_images(body, request_id=request_id)
