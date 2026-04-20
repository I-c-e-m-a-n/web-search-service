# ---------------------------------------------------------------------------
# models/provider.py — provider info, capability, health, and error schemas
# ---------------------------------------------------------------------------
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import SafeSearch, TimeRange, Vertical


# ─────────────────────────────────────── Status ──────────────────────────────

class ProviderStatus(str, Enum):
    ENABLED = "enabled"
    DISABLED = "disabled"
    ERROR = "error"
    NO_CREDENTIALS = "no_credentials"


# ─────────────────────────────────────── Typed capability ────────────────────

class ProviderCapability(BaseModel):
    """Describes one capability a provider exposes (e.g. web, news, images).

    This replaces the old ``list[str]`` on ProviderInfo with structured detail
    about what the capability actually supports so callers can make routing
    decisions without inspecting provider source code.
    """

    vertical: Vertical
    supports_safe_search: bool = False
    supports_time_range: bool = False
    supported_safe_search_values: list[SafeSearch] = Field(default_factory=list)
    supported_time_range_values: list[TimeRange] = Field(default_factory=list)
    max_results: int = 100
    notes: str = ""


# ─────────────────────────────────────── Provider health ─────────────────────

class ProviderHealthStatus(str, Enum):
    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"
    UNKNOWN = "unknown"


class ProviderHealth(BaseModel):
    """Live health snapshot for a single provider.

    Returned by ``SearchProvider.health()`` and aggregated in GET /v1/health.
    """

    provider_id: str
    status: ProviderHealthStatus
    available: bool
    latency_ms: float | None = Field(
        default=None,
        description="Last measured round-trip latency, None if not yet probed.",
    )
    last_error: str | None = Field(
        default=None,
        description="Most recent error message if status is not OK.",
    )
    checked_at: datetime | None = None


# ─────────────────────────────────────── Provider error ──────────────────────

class ProviderErrorCode(str, Enum):
    """Structured error codes for provider-level failures.

    These are distinct from the service-level ErrorCode in core/errors.py so
    that multiple provider errors can coexist in a single response envelope.
    """

    TIMEOUT = "TIMEOUT"
    AUTH_FAILED = "AUTH_FAILED"
    RATE_LIMITED = "RATE_LIMITED"
    UPSTREAM_HTTP_ERROR = "UPSTREAM_HTTP_ERROR"
    PARSE_ERROR = "PARSE_ERROR"
    UNSUPPORTED_VERTICAL = "UNSUPPORTED_VERTICAL"
    PROVIDER_DISABLED = "PROVIDER_DISABLED"
    UNKNOWN = "UNKNOWN"


class ProviderError(BaseModel):
    """Typed error emitted when a provider call fails.

    Stored in ``ProviderBucket.provider_error`` instead of the bare string
    ``ProviderBucket.error`` (legacy field kept for back-compat).
    """

    provider_id: str
    code: ProviderErrorCode
    message: str
    retryable: bool = Field(
        default=False,
        description="True when the caller may safely retry without changing the request.",
    )
    http_status: int | None = None


# ─────────────────────────────────────── Info / listing ──────────────────────

class CircuitBreakerState(str, Enum):
    """Circuit breaker state for resilience tracking."""
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class ProviderHealthDetails(BaseModel):
    """Extended health details including circuit breaker and usage stats."""
    circuit_breaker_state: CircuitBreakerState = CircuitBreakerState.CLOSED
    circuit_failure_count: int = 0
    circuit_total_calls: int = 0
    circuit_blocked_calls: int = 0
    health_status: ProviderHealthStatus = ProviderHealthStatus.UNKNOWN
    last_error: str | None = None


class ProviderInfo(BaseModel):
    id: str
    name: str
    description: str
    status: ProviderStatus
    requires_api_key: bool
    supported_languages: list[str] = Field(default_factory=list)
    supports_safe_search: bool = False
    rate_limit_per_minute: int | None = None
    # Typed capabilities (replaces plain list[str])
    provider_capabilities: list[ProviderCapability] = Field(default_factory=list)
    # Legacy flat list kept for backward compat with existing OpenAPI consumers
    capabilities: list[str] = Field(default_factory=list)
    # Resilience health details
    health: ProviderHealthDetails | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class ProvidersResponse(BaseModel):
    providers: list[ProviderInfo]
    total: int
    enabled_count: int


# ─────────────────────────────────────── Service capabilities ────────────────

class CapabilityInfo(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class CapabilitiesResponse(BaseModel):
    service: str
    version: str
    capabilities: list[CapabilityInfo]
