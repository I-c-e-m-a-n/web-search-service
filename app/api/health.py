# ---------------------------------------------------------------------------
# api/health.py — GET /v1/health
# ---------------------------------------------------------------------------
from __future__ import annotations

import time
from datetime import datetime, timezone

from fastapi import APIRouter, Request

from app.core.config import get_settings
from app.models.health import ComponentHealth, ComponentStatus, HealthResponse
from app.providers import registry

router = APIRouter(tags=["Observability"])

_START_TIME = time.time()


@router.get(
    "/v1/health",
    response_model=HealthResponse,
    summary="Service health check",
    description=(
        "Returns overall service health and per-component status.  "
        "A `200` response with `status=ok` means the service is fully operational.  "
        "`status=degraded` means at least one non-critical component is unhealthy."
    ),
)
async def health(request: Request) -> HealthResponse:
    settings = get_settings()
    all_providers = registry.get_all()
    enabled_providers = registry.get_enabled()

    from app.models.provider import ProviderHealthStatus

    provider_components = [
        ComponentHealth(
            name=f"provider:{p.provider_id}",
            status=ComponentStatus.OK if p.is_available() else ComponentStatus.DOWN,
            detail={
                "available": p.is_available(),
                "display_name": p.display_name,
                "capabilities": [c.vertical.value for c in p.get_capabilities()],
            },
        )
        for p in all_providers
    ]

    # Overall status: degraded if any enabled provider is down, ok otherwise
    enabled_ids = {p.provider_id for p in enabled_providers}
    any_down = any(
        c.status == ComponentStatus.DOWN
        for c in provider_components
        if c.name.split(":")[1] in enabled_ids
    )
    overall = ComponentStatus.DEGRADED if any_down else ComponentStatus.OK

    # Edge case: no providers at all → service is basically non-functional
    if not all_providers:
        overall = ComponentStatus.DEGRADED

    return HealthResponse(
        status=overall,
        version=settings.app_version,
        environment=settings.environment,
        uptime_seconds=round(time.time() - _START_TIME, 2),
        timestamp=datetime.now(tz=timezone.utc),
        components=provider_components,
    )
