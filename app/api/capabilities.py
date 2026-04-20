# ---------------------------------------------------------------------------
# api/capabilities.py — GET /v1/capabilities
# ---------------------------------------------------------------------------
from __future__ import annotations

from fastapi import APIRouter

from app.core.config import get_settings
from app.models.provider import CapabilitiesResponse, CapabilityInfo

router = APIRouter(tags=["Meta"])

_CAPABILITIES = [
    CapabilityInfo(
        name="web_search",
        description="Execute a web search query across one or more providers and return merged, ranked results.",
        parameters={
            "query": {"type": "string", "required": True, "max_length": 512},
            "max_results": {"type": "integer", "default": 10, "min": 1, "max": 100},
            "language": {"type": "string", "default": "en"},
            "safe_search": {"type": "enum", "values": ["off", "moderate", "strict"], "default": "moderate"},
            "provider_ids": {"type": "array[string]", "required": False, "description": "Restrict to specific providers"},
            "format": {"type": "enum", "values": ["standard", "detailed"], "default": "standard"},
            "include_raw": {"type": "boolean", "default": False},
        },
    ),
    CapabilityInfo(
        name="provider_listing",
        description="List all registered providers and their current availability status.",
        parameters={},
    ),
    CapabilityInfo(
        name="health_check",
        description="Inspect per-component health and overall service liveness.",
        parameters={},
    ),
]


@router.get(
    "/v1/capabilities",
    response_model=CapabilitiesResponse,
    summary="Describe all service capabilities",
    description="Returns a machine-readable capability manifest for this service version.",
)
async def capabilities() -> CapabilitiesResponse:
    settings = get_settings()
    return CapabilitiesResponse(
        service=settings.app_name,
        version=settings.app_version,
        capabilities=_CAPABILITIES,
    )
