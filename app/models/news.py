# ---------------------------------------------------------------------------
# models/news.py — canonical news search request / response schemas
#
# Public API contract:
#   POST /v1/news  →  NewsSearchRequest  →  SearchEnvelope[list[NormalizedResult]]
# ---------------------------------------------------------------------------
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.common import NormalizedResult, ResponseMeta, SearchEnvelope
from app.models.enums import Provider, SafeSearch, TimeRange


class NewsSearchRequest(BaseModel):
    """Body for POST /v1/news."""

    query: str = Field(..., min_length=1, max_length=512, description="News search query")
    provider: Provider = Field(default=Provider.AUTO)
    max_results: int = Field(default=10, ge=1, le=100)
    language: str = Field(default="en", min_length=2, max_length=10)
    region: str = Field(default="", max_length=10, description="Region/market code, e.g. 'us-en'")
    safe_search: SafeSearch = SafeSearch.MODERATE
    time_range: TimeRange = TimeRange.NONE
    include_debug: bool = False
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
    def _merge_include_raw(self) -> "NewsSearchRequest":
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


class NewsSearchMeta(ResponseMeta):
    """Extended metadata specific to news search responses."""

    safe_search: SafeSearch
    time_range: TimeRange
    region: str = ""

    model_config = {"populate_by_name": True}


# Concrete type alias used as the route response_model.
# NormalizedResult.thumbnail_url carries the article image when available.
# NormalizedResult.source carries the publisher name.
NewsSearchResponse = SearchEnvelope[list[NormalizedResult]]
