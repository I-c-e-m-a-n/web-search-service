# ---------------------------------------------------------------------------
# models/fetch.py — canonical fetch/extract request / response schemas
#
# Public API contract:
#   POST /v1/fetch  →  FetchRequest  →  SearchEnvelope[FetchResult]
#
# Fetches a single URL, extracts content according to extract_mode, and
# returns a structured result.  No search is performed.
# ---------------------------------------------------------------------------
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.models.common import ResponseMeta, SearchEnvelope
from app.models.enums import ExtractMode, Provider, Vertical


# ─────────────────────────────────────── Result ──────────────────────────────

class PageMetadata(BaseModel):
    """Structured metadata extracted from the page <head> and OG/Twitter tags."""

    title: str = ""
    description: str = ""
    author: str = ""
    published_at: datetime | None = None
    modified_at: datetime | None = None
    language: str = ""
    canonical_url: str = ""
    og_title: str = ""
    og_description: str = ""
    og_image: str = ""
    og_type: str = ""
    twitter_card: str = ""
    keywords: list[str] = Field(default_factory=list)


class FetchResult(BaseModel):
    """Extracted content from a single fetched URL.

    Provider-specific fields (e.g. raw HTTP response headers) must never
    appear here; they belong in ``debug.provider_raw`` on the envelope.
    """

    url: str = Field(description="The final URL after any redirects")
    requested_url: str = Field(description="The URL as submitted in the request")
    status_code: int = Field(description="HTTP status code of the final response")
    content_type: str = Field(default="", description="Content-Type header value")
    extract_mode: ExtractMode
    metadata: PageMetadata = Field(default_factory=PageMetadata)

    # Extraction attribution
    extractor_used: str = Field(
        default="",
        description="Which extractor produced the text: 'trafilatura', 'readability', or 'none'",
    )

    # Article-level fields populated by the extractor
    title: str = Field(default="", description="Article title from extractor (may differ from metadata.title)")
    byline: str = Field(default="", description="Author byline as returned by the extractor")
    site_name: str = Field(default="", description="Publisher/site name from the extractor")
    published_at: str = Field(default="", description="Publication date string as returned by the extractor")
    language: str = Field(default="", description="Detected language of the extracted text")

    # Main text — populated when extract_mode is MAIN_TEXT
    text: str = Field(
        default="",
        description="Readability-extracted article text (markdown or plain).  "
                    "Non-empty only when extract_mode=main_text.",
    )
    word_count: int = Field(default=0, ge=0)

    # Raw HTML — populated when extract_mode is RAW_HTML or include_html=True
    html: str = Field(
        default="",
        description="Full page HTML.  Non-empty when extract_mode=raw_html or include_html=True.",
    )


# ─────────────────────────────────────── Request ─────────────────────────────

class FetchRequest(BaseModel):
    """Body for POST /v1/fetch."""

    url: str = Field(..., description="The URL to fetch and extract")
    extract_mode: ExtractMode = ExtractMode.MAIN_TEXT
    provider: Provider = Field(
        default=Provider.AUTO,
        description="Which provider/fetcher backend to use.  AUTO selects the best available.",
    )
    language: str = Field(
        default="",
        max_length=10,
        description="Hint to the extractor for language-specific post-processing",
    )
    include_html: bool = Field(
        default=False,
        description="When True, include the raw HTML in the response regardless of extract_mode",
    )
    include_metadata: bool = Field(
        default=True,
        description="When False, skip <head> metadata parsing for faster extraction",
    )
    timeout_ms: int = Field(
        default=0,
        ge=0,
        le=60_000,
        description="Per-request fetch timeout in milliseconds.  0 = use service default.",
    )
    include_debug: bool = False

    @field_validator("url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("url must not be blank")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("url must start with http:// or https://")
        return v

    @field_validator("language")
    @classmethod
    def _normalise_language(cls, v: str) -> str:
        return v.strip().lower()


# ─────────────────────────────────────── Response metadata ───────────────────

class FetchMeta(ResponseMeta):
    """Metadata specific to fetch/extract responses.

    ``query`` is always empty (no search performed).
    ``vertical`` is not a search vertical; we reuse NONE via a fixed value.
    """

    extract_mode: ExtractMode
    final_url: str = ""
    fetch_status_code: int = 0

    model_config = {"populate_by_name": True}


# Concrete type alias used as the route response_model
FetchResponse = SearchEnvelope[FetchResult]
