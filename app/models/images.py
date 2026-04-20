# ---------------------------------------------------------------------------
# models/images.py — canonical image search request / response schemas
#
# Public API contract:
#   POST /v1/images  →  ImageSearchRequest  →  SearchEnvelope[list[ImageResult]]
#
# ImageResult extends NormalizedResult with image-specific dimensions.
# No provider-specific fields; anything extra belongs in debug.provider_raw.
# ---------------------------------------------------------------------------
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator  # noqa: F401 model_validator used below

from app.models.common import NormalizedResult, ResponseMeta, SearchEnvelope
from app.models.enums import Provider, SafeSearch, TimeRange


# ─────────────────────────────────────── Result ──────────────────────────────

class ImageResult(NormalizedResult):
    """A single image search result.

    Inherits the full NormalizedResult contract.
    ``thumbnail_url`` from the base model carries the preview image.
    ``url`` is the page the image was found on (landing page).
    ``image_url`` is the direct image source URL.
    """

    image_url: str = Field(default="", description="Direct URL to the full-resolution image")
    width: int | None = Field(default=None, description="Image width in pixels, when available")
    height: int | None = Field(default=None, description="Image height in pixels, when available")
    format: str = Field(default="", description="Image format hint, e.g. 'jpeg', 'png', 'webp'")


# ─────────────────────────────────────── Request ─────────────────────────────

class ImageSearchRequest(BaseModel):
    """Body for POST /v1/images."""

    query: str = Field(..., min_length=1, max_length=512, description="Image search query")
    provider: Provider = Field(default=Provider.AUTO)
    max_results: int = Field(default=10, ge=1, le=50)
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
    def _merge_include_raw(self) -> "ImageSearchRequest":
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


# ─────────────────────────────────────── Response metadata ───────────────────

class ImageSearchMeta(ResponseMeta):
    """Extended metadata specific to image search responses."""

    safe_search: SafeSearch
    time_range: TimeRange
    region: str = ""

    model_config = {"populate_by_name": True}


# Concrete type alias used as the route response_model
ImageSearchResponse = SearchEnvelope[list[ImageResult]]
