# ---------------------------------------------------------------------------
# providers/searxng.py — SearXNG self-hosted metasearch provider
#
# SearXNG is a privacy-respecting, self-hosted metasearch engine.
# Docs: https://searxng.github.io/searxng/
#
# Preferred first-choice for `auto` routing:
#   - No external API key required (auth is optional per-instance).
#   - Supports web, news, and images verticals via the `categories` param.
#   - Returns structured JSON that maps cleanly to InternalSearchResult.
#
# Configuration (all via environment / Settings):
#   SEARXNG_BASE_URL  — required, e.g. http://localhost:8080
#   SEARXNG_API_KEY   — optional, only if the instance requires auth
#   HTTP_TIMEOUT_*_S  — shared client timeouts; passed as timeout_s at startup
# ---------------------------------------------------------------------------
from __future__ import annotations

import time
from datetime import datetime, timezone

import httpx

from app.core.logging import get_logger
from app.models.enums import SafeSearch, TimeRange, Vertical
from app.models.images import ImageSearchRequest
from app.models.news import NewsSearchRequest
from app.models.provider import (
    ProviderCapability,
    ProviderErrorCode,
    ProviderHealth,
    ProviderHealthStatus,
)
from app.models.search import InternalSearchResult, ProviderBucket, SearchRequest
from app.providers.base import BaseSearchProvider, make_provider_error

_log = get_logger(__name__)

# ─────────────────────────────────────── SearXNG category labels ─────────────
_CATEGORY_GENERAL = "general"
_CATEGORY_NEWS = "news"
_CATEGORY_IMAGES = "images"

# ─────────────────────────────────────── param maps ──────────────────────────

# SearXNG safesearch: 0 = off, 1 = moderate, 2 = strict
_SAFE_MAP: dict[SafeSearch, int] = {
    SafeSearch.OFF: 0,
    SafeSearch.MODERATE: 1,
    SafeSearch.STRICT: 2,
}

# SearXNG time_range strings (None → omit the param)
_TIME_MAP: dict[TimeRange, str | None] = {
    TimeRange.NONE: None,
    TimeRange.DAY: "day",
    TimeRange.WEEK: "week",
    TimeRange.MONTH: "month",
    TimeRange.YEAR: "year",
}

# Default timeout for the health probe (cheap, should be fast)
_HEALTH_PROBE_TIMEOUT_S: float = 5.0


def build_query_params(
    query: str,
    categories: str,
    language: str,
    safe_search: SafeSearch,
    time_range: TimeRange,
) -> dict[str, str | int]:
    """Translate canonical request fields into SearXNG query parameters.

    Kept as a module-level function so it is independently unit-testable
    without constructing an HTTP client or a full provider instance.
    """
    params: dict[str, str | int] = {
        "q": query,
        "categories": categories,
        "language": language or "en",
        "safesearch": _SAFE_MAP.get(safe_search, _SAFE_MAP[SafeSearch.MODERATE]),
        "format": "json",
        "pageno": 1,
    }
    tr = _TIME_MAP.get(time_range)
    if tr is not None:
        params["time_range"] = tr
    return params


class SearXNGProvider(BaseSearchProvider):
    """SearXNG self-hosted metasearch provider.

    Preferred for ``auto`` routing; no API key needed by default.
    Configure SEARXNG_BASE_URL to point at your instance.

    All raw SearXNG response fields are kept in ``InternalSearchResult.raw``
    and are only surfaced to callers when ``include_debug=True`` — they never
    appear in the normalized public schema.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str = "",
        timeout_s: float = 30.0,
    ) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key        # optional; only if instance requires auth
        self._timeout_s = timeout_s    # read from config at startup

    # ──────────────────────────────────── identity ───────────────────────────

    @property
    def provider_id(self) -> str:
        return "searxng"

    @property
    def display_name(self) -> str:
        return "SearXNG"

    @property
    def description(self) -> str:
        return (
            "Self-hosted SearXNG metasearch — aggregates multiple engines, "
            "supports web, news and image verticals, no API key required."
        )

    @property
    def requires_api_key(self) -> bool:
        return False

    @property
    def supported_languages(self) -> list[str]:
        return []  # instance-dependent; SearXNG passes through to underlying engines

    @property
    def rate_limit_per_minute(self) -> int | None:
        return None  # instance-dependent

    # ──────────────────────────────────── availability ───────────────────────

    def is_available(self) -> bool:
        return bool(self._base_url)

    # ──────────────────────────────────── capabilities ───────────────────────

    def get_capabilities(self) -> list[ProviderCapability]:
        return [
            ProviderCapability(
                vertical=Vertical.WEB,
                supports_safe_search=True,
                supports_time_range=True,
                supported_safe_search_values=list(SafeSearch),
                supported_time_range_values=list(TimeRange),
                max_results=50,
            ),
            ProviderCapability(
                vertical=Vertical.NEWS,
                supports_safe_search=True,
                supports_time_range=True,
                supported_safe_search_values=list(SafeSearch),
                supported_time_range_values=list(TimeRange),
                max_results=50,
            ),
            ProviderCapability(
                vertical=Vertical.IMAGES,
                supports_safe_search=True,
                supports_time_range=False,
                supported_safe_search_values=list(SafeSearch),
                max_results=50,
            ),
        ]

    # ──────────────────────────────────── health ─────────────────────────────

    async def health(self) -> ProviderHealth:
        """Probe the SearXNG /healthz endpoint.

        Uses a short fixed timeout so a slow instance is detected quickly.
        Does not call the search endpoint; the /healthz route is a simple
        lightweight liveness check that SearXNG exposes by default.
        """
        if not self._base_url:
            return ProviderHealth(
                provider_id=self.provider_id,
                status=ProviderHealthStatus.DOWN,
                available=False,
                last_error="SEARXNG_BASE_URL is not configured.",
            )
        t0 = time.perf_counter()
        try:
            resp = await self._client.get(
                f"{self._base_url}/healthz",
                timeout=_HEALTH_PROBE_TIMEOUT_S,
            )
            latency_ms = round((time.perf_counter() - t0) * 1000, 2)
            ok = resp.status_code < 500
            return ProviderHealth(
                provider_id=self.provider_id,
                status=ProviderHealthStatus.OK if ok else ProviderHealthStatus.DEGRADED,
                available=ok,
                latency_ms=latency_ms,
            )
        except Exception as exc:  # noqa: BLE001
            return ProviderHealth(
                provider_id=self.provider_id,
                status=ProviderHealthStatus.DOWN,
                available=False,
                last_error=str(exc),
            )

    # ──────────────────────────────────── search verticals ───────────────────

    async def search_web(self, request: SearchRequest) -> ProviderBucket:
        return await self._query(
            query=request.query,
            categories=_CATEGORY_GENERAL,
            language=request.language,
            safe_search=request.safe_search,
            time_range=request.time_range,
            max_results=request.max_results,
            include_debug=request.include_debug,
        )

    async def search_news(self, request: NewsSearchRequest) -> ProviderBucket:
        return await self._query(
            query=request.query,
            categories=_CATEGORY_NEWS,
            language=request.language,
            safe_search=request.safe_search,
            time_range=request.time_range,
            max_results=request.max_results,
            include_debug=request.include_debug,
        )

    async def search_images(self, request: ImageSearchRequest) -> ProviderBucket:
        return await self._query(
            query=request.query,
            categories=_CATEGORY_IMAGES,
            language=request.language,
            safe_search=request.safe_search,
            time_range=request.time_range,
            max_results=request.max_results,
            include_debug=request.include_debug,
        )

    # ──────────────────────────────────── core HTTP ──────────────────────────

    async def _query(
        self,
        *,
        query: str,
        categories: str,
        language: str,
        safe_search: SafeSearch,
        time_range: TimeRange,
        max_results: int,
        include_debug: bool,
    ) -> ProviderBucket:
        t0 = time.perf_counter()

        params = build_query_params(query, categories, language, safe_search, time_range)
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        # ── HTTP call ────────────────────────────────────────────────────────
        try:
            resp = await self._client.get(
                f"{self._base_url}/search",
                params=params,
                headers=headers,
                timeout=self._timeout_s,
            )
            resp.raise_for_status()
        except httpx.TimeoutException as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.warning("searxng timeout [%s]: %s", categories, exc)
            err = make_provider_error(
                self.provider_id, ProviderErrorCode.TIMEOUT,
                f"Timeout after {self._timeout_s}s", retryable=True,
            )
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)
        except httpx.HTTPStatusError as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.warning("searxng http %s [%s]", exc.response.status_code, categories)
            err = make_provider_error(
                self.provider_id, ProviderErrorCode.UPSTREAM_HTTP_ERROR,
                f"HTTP {exc.response.status_code}",
                http_status=exc.response.status_code,
            )
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)
        except Exception as exc:  # noqa: BLE001
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.exception("searxng unexpected error [%s]", categories)
            err = make_provider_error(self.provider_id, ProviderErrorCode.UNKNOWN, str(exc))
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)

        # ── JSON decode ──────────────────────────────────────────────────────
        # Separated from the HTTP block so decode failures produce PARSE_ERROR,
        # not UNKNOWN, and are distinguishable in structured error codes.
        try:
            data: dict = resp.json()
        except Exception as exc:  # noqa: BLE001
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.error("searxng malformed JSON [%s]: %s", categories, exc)
            err = make_provider_error(
                self.provider_id, ProviderErrorCode.PARSE_ERROR,
                f"JSON decode failed: {exc}",
            )
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)

        # ── Parse results ────────────────────────────────────────────────────
        raw_results = data.get("results")
        if not isinstance(raw_results, list):
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.error("searxng unexpected schema [%s]: 'results' is %s", categories, type(raw_results).__name__)
            err = make_provider_error(
                self.provider_id, ProviderErrorCode.PARSE_ERROR,
                "Response JSON missing 'results' list",
            )
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)

        items = _parse_results(raw_results, max_results)
        elapsed = round((time.perf_counter() - t0) * 1000, 2)

        if not items:
            _log.info("searxng [%s] empty result set for query=%r in %.0fms", categories, query, elapsed)
        else:
            _log.debug("searxng [%s] %d results in %.0fms", categories, len(items), elapsed)

        return ProviderBucket(
            provider_id=self.provider_id,
            items=items,
            total_estimated=data.get("number_of_results"),
            elapsed_ms=elapsed,
            raw_response=data if include_debug else None,
        )


# ─────────────────────────────────────── result parsing ──────────────────────
# Module-level so it is testable without constructing a provider instance.

def _parse_results(results: list[dict], max_results: int) -> list[InternalSearchResult]:
    """Map a SearXNG JSON results list to InternalSearchResult objects.

    Strict field mapping rules:
    - Only fields declared on InternalSearchResult appear in public output.
    - Extra SearXNG-specific fields (img_src, width, height, etc.) go into
      ``raw`` so they are available for downstream promotion (e.g. ImageResult)
      without leaking into the normalized schema directly.
    - Rows missing a non-empty ``url`` are silently skipped.
    - ``published_at`` is parsed from the SearXNG ``publishedDate`` ISO string;
      parse failures result in None rather than an error.
    """
    items: list[InternalSearchResult] = []
    for pos, r in enumerate(results[:max_results], start=1):
        if not isinstance(r, dict):
            _log.debug("searxng: skipping non-dict result at position %d", pos)
            continue

        url = r.get("url", "")
        if not url:
            _log.debug("searxng: skipping result at position %d — missing url", pos)
            continue

        items.append(
            InternalSearchResult(
                title=r.get("title", ""),
                url=url,
                snippet=r.get("content", ""),
                displayed_url=r.get("pretty_url") or url,
                source=r.get("engine", ""),
                published_at=_parse_date(r.get("publishedDate")),
                language=r.get("language", ""),
                thumbnail_url=r.get("thumbnail") or None,
                provider_rank=pos,
                # Raw stores extra SearXNG fields; only surfaced via debug.
                # img_src is stored here for ImageResult promotion in api/images.py.
                raw=_extract_raw(r),
            )
        )
    return items


def _parse_date(value: str | None) -> datetime | None:
    """Parse a SearXNG publishedDate string (ISO 8601) to a UTC datetime."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.rstrip("Z"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, AttributeError):
        return None


def _extract_raw(r: dict) -> dict:
    """Collect extra SearXNG fields that do not map to InternalSearchResult.

    These fields are used by:
    - api/images.py: promotes img_src/width/height into ImageResult.
    - debug responses: only visible when include_debug=True.
    """
    raw: dict = {}
    for key in ("img_src", "thumbnail_src", "width", "height", "source", "engines", "score", "category"):
        if key in r:
            raw[key] = r[key]
    return raw
