# ---------------------------------------------------------------------------
# models/search.py — canonical web search request / response schemas
#
# Public API contract:
#   POST /v1/search  →  SearchRequest  →  SearchEnvelope[list[NormalizedResult]]
#
# Internal plumbing types (ProviderBucket, InternalSearchResult) are NOT
# exposed in the public OpenAPI schema; they live here for use by the
# ranking/merger layer only.
# ---------------------------------------------------------------------------
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.common import NormalizedResult, ResponseMeta, SearchEnvelope
from app.models.enums import Provider, SafeSearch, TimeRange, Vertical

# Re-export SafeSearch so existing imports from this module don't break
__all__ = [
    "SearchRequest",
    "SearchResponse",
    "ProviderBucket",
    "InternalSearchResult",
    "SafeSearch",
]


# ─────────────────────────────────────── Public request ──────────────────────

class SearchRequest(BaseModel):
    """Body for POST /v1/search."""

    query: str = Field(..., min_length=1, max_length=512, description="Search query string")
    provider: Provider = Field(default=Provider.AUTO, description="Provider to use; AUTO lets the service decide")
    max_results: int = Field(default=10, ge=1, le=100)
    language: str = Field(default="en", min_length=2, max_length=10)
    region: str = Field(default="", max_length=10, description="Region/market code, e.g. 'us-en', 'de-de'")
    safe_search: SafeSearch = SafeSearch.MODERATE
    time_range: TimeRange = TimeRange.NONE
    include_debug: bool = Field(default=False, description="Populate debug.provider_raw in the response")
    include_raw_provider_payload: bool = Field(
        default=False,
        description="Alias for include_debug; when True the raw provider response is included under debug.provider_raw",
    )
    domain_allowlist: list[str] = Field(
        default_factory=list,
        description="If non-empty, only results whose URL host matches one of these domains are returned",
        max_length=50,
    )
    blocked_domains: list[str] = Field(
        default_factory=list,
        description="Results whose URL host matches any of these domains are removed",
        max_length=50,
    )

    @model_validator(mode="after")
    def _merge_include_raw(self) -> "SearchRequest":
        if self.include_raw_provider_payload:
            self.include_debug = True
        return self

    @field_validator("query")
    @classmethod
    def _strip_query(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("query must not be blank after stripping whitespace")
        return v

    @field_validator("language")
    @classmethod
    def _normalise_language(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("region")
    @classmethod
    def _normalise_region(cls, v: str) -> str:
        return v.strip().lower()


# ─────────────────────────────────────── Public response ─────────────────────

class WebSearchMeta(ResponseMeta):
    """Extended metadata specific to web search responses."""

    safe_search: SafeSearch
    time_range: TimeRange
    region: str = ""

    model_config = {"populate_by_name": True}


# Concrete type alias used as the route response_model
SearchResponse = SearchEnvelope[list[NormalizedResult]]


# ─────────────────────────────────────── Internal plumbing (not in schema) ───

class InternalSearchResult(BaseModel):
    """Internal representation before normalisation.  Never returned to callers."""

    title: str
    url: str
    snippet: str = ""
    displayed_url: str = ""
    source: str = ""
    published_at: datetime | None = None
    language: str = ""
    thumbnail_url: str | None = None
    provider_rank: int = 0
    raw: dict[str, Any] = Field(default_factory=dict)


class ProviderBucket(BaseModel):
    """Raw output from a single provider before merging.  Not in public schema."""

    provider_id: str
    items: list[InternalSearchResult] = Field(default_factory=list)
    total_estimated: int | None = None
    elapsed_ms: float = 0.0
    # Legacy bare-string error (back-compat); prefer provider_error.
    error: str | None = None
    # Typed structured error — set alongside error when available.
    provider_error: Any | None = Field(default=None, exclude=True)
    raw_response: dict[str, Any] | None = None
