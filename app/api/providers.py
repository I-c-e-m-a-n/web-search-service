# ---------------------------------------------------------------------------
# api/providers.py — GET /v1/providers
# ---------------------------------------------------------------------------
from __future__ import annotations

from fastapi import APIRouter

from app.models.provider import (
    CircuitBreakerState,
    ProviderHealthDetails,
    ProviderHealthStatus,
    ProvidersResponse,
    ProviderStatus,
)
from app.providers import registry
from app.services.resilience import get_circuit_breaker_registry

router = APIRouter(tags=["Providers"])


@router.get(
    "/v1/providers",
    response_model=ProvidersResponse,
    summary="List all registered search providers",
    description=(
        "Returns metadata and current status for every provider registered at startup.  "
        "Includes circuit breaker state and health metrics for resilience monitoring.  "
        "Use `status=enabled` to identify providers that are ready to serve queries."
    ),
)
async def list_providers() -> ProvidersResponse:
    all_providers = registry.get_all()
    circuits = get_circuit_breaker_registry()
    
    infos = []
    for provider in all_providers:
        info = provider.get_info()
        
        # Add circuit breaker health details
        cb = circuits.get(info.id)
        cb_stats = cb.get_stats()
        
        # Map circuit state to enum
        state_map = {
            "closed": CircuitBreakerState.CLOSED,
            "open": CircuitBreakerState.OPEN,
            "half_open": CircuitBreakerState.HALF_OPEN,
        }
        
        # Determine health status based on circuit state and provider status
        if info.status != ProviderStatus.ENABLED:
            health_status = ProviderHealthStatus.DOWN
        elif cb_stats["state"] == "open":
            health_status = ProviderHealthStatus.DEGRADED
        elif cb_stats["state"] == "half_open":
            health_status = ProviderHealthStatus.DEGRADED
        else:
            health_status = ProviderHealthStatus.OK
        
        info.health = ProviderHealthDetails(
            circuit_breaker_state=state_map.get(cb_stats["state"], CircuitBreakerState.CLOSED),
            circuit_failure_count=cb_stats["failure_count"],
            circuit_total_calls=cb_stats["total_calls"],
            circuit_blocked_calls=cb_stats["blocked_calls"],
            health_status=health_status,
        )
        
        infos.append(info)
    
    enabled_count = sum(1 for i in infos if i.status == ProviderStatus.ENABLED)
    return ProvidersResponse(
        providers=infos,
        total=len(infos),
        enabled_count=enabled_count,
    )
