# ---------------------------------------------------------------------------
# models/common.py — shared envelope, normalized result, and error models
# ---------------------------------------------------------------------------
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Generic, TypeVar

from pydantic import BaseModel, Field

from app.models.enums import Provider, Vertical

# ─────────────────────────────────────── Normalized result ───────────────────

class NormalizedResult(BaseModel):
    """Provider-agnostic representation of a single search result.

    All fields are guaranteed present (empty string / None for optional).
    No provider-specific keys are allowed at this level; anything extra
    belongs inside ``debug.raw`` on the envelope.
    """

    rank: int = Field(description="1-based rank in the final merged result set")
    title: str = Field(description="Page or article title, HTML-stripped")
    url: str = Field(description="Canonical destination URL")
    display_url: str = Field(default="", description="Short human-readable URL (host + path)")
    snippet: str = Field(default="", description="Short descriptive excerpt, HTML-stripped")
    source: str = Field(default="", description="Publisher / site name when available")
    published_at: datetime | None = Field(default=None, description="Publication timestamp (UTC) when known")
    language: str = Field(default="", description="BCP-47 language tag, e.g. 'en'")
    thumbnail_url: str | None = Field(default=None, description="Thumbnail image URL (images/news verticals)")
    score: float = Field(default=0.0, ge=0.0, le=1.0, description="Normalised composite relevance score [0, 1]")
    provider_rank: int = Field(default=0, description="Original rank reported by the upstream provider (0 = unknown)")


# ─────────────────────────────────────── Error atom ──────────────────────────

class ResponseError(BaseModel):
    """A single error entry within the response envelope."""

    code: str = Field(description="Machine-readable error code")
    message: str
    provider: Provider | None = Field(default=None, description="Which provider produced this error, if applicable")


# ─────────────────────────────────────── Debug / raw bucket ──────────────────

class DebugInfo(BaseModel):
    """Opaque debug payload.  Only populated when the request sets ``include_debug=True``."""

    provider_raw: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Per-provider raw response buckets.  Shape is provider-specific.",
    )
    provider_timings_ms: dict[str, float] = Field(
        default_factory=dict,
        description="Per-provider wall-clock time in milliseconds.",
    )


# ─────────────────────────────────────── Shared response meta ────────────────

class ResponseMeta(BaseModel):
    """Structured metadata attached to every search/fetch response."""

    vertical: Vertical
    query: str = Field(default="", description="Echoed search query (empty for fetch requests)")
    language: str = Field(default="en")
    total_results: int = Field(default=0)
    providers_queried: list[str] = Field(default_factory=list)
    providers_succeeded: list[str] = Field(default_factory=list)
    providers_failed: list[str] = Field(default_factory=list)
    timestamp: datetime


# ─────────────────────────────────────── Generic response envelope ────────────

T = TypeVar("T")


class SearchEnvelope(BaseModel, Generic[T]):
    """Top-level response envelope for all search and fetch endpoints.

    ``data`` is typed per-vertical (``list[NormalizedResult]``,
    ``FetchResult``, etc.).  ``errors`` is non-empty only when something
    partially or fully failed.
    """

    request_id: str = Field(description="Echoed from X-Request-ID header")
    provider_used: Provider = Field(description="Provider that was actually used to serve the request")
    took_ms: float = Field(description="Total server-side latency in milliseconds")
    meta: Any = Field(description="Vertical-specific response metadata (ResponseMeta or subtype)")
    data: T
    errors: list[ResponseError] = Field(default_factory=list)
    debug: DebugInfo | None = Field(
        default=None,
        description="Debug payload — only present when include_debug=True",
    )
