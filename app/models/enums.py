# ---------------------------------------------------------------------------
# models/enums.py — canonical enums shared across all search verticals
# ---------------------------------------------------------------------------
from __future__ import annotations

from enum import Enum


class Provider(str, Enum):
    """Which backend provider to route the request to."""
    AUTO = "auto"                       # service picks the best available provider
    SEARXNG = "searxng"                 # self-hosted SearXNG aggregator
    DDGS = "ddgs"                       # duckduckgo_search Python library (DDGS)
    DUCKDUCKGO_INSTANT = "duckduckgo_instant"  # DDG Instant Answer API


class Vertical(str, Enum):
    """Search vertical / content type."""
    WEB = "web"
    NEWS = "news"
    IMAGES = "images"


class SafeSearch(str, Enum):
    OFF = "off"
    MODERATE = "moderate"
    STRICT = "strict"


class TimeRange(str, Enum):
    NONE = "none"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


class ExtractMode(str, Enum):
    MAIN_TEXT = "main_text"         # readability-style article text
    METADATA_ONLY = "metadata_only" # title, description, OG tags only
    RAW_HTML = "raw_html"           # full HTML string
