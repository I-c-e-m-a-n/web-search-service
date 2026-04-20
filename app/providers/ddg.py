# ---------------------------------------------------------------------------
# providers/ddg.py
#
# Two providers live here:
#
#   DDGSProvider  (provider_id="ddgs") — primary implementation.
#     Calls a DDGS API server over HTTP/JSON (base URL from config).
#     Supports web, news, and images verticals.
#     Used as AUTO fallback when SearXNG is unavailable or returns empty.
#
#   DuckDuckGoProvider  (provider_id="ddg") — legacy HTML scraper.
#     Kept for back-compat only; web-only, regex-parses HTML.
#     Not registered in the AUTO preference chain.
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from html import unescape

import httpx

from app.core.logging import get_logger
from app.models.enums import SafeSearch, TimeRange, Vertical
from app.models.images import ImageSearchRequest
from app.models.news import NewsSearchRequest
from app.models.provider import (
    ProviderCapability,
    ProviderError,
    ProviderErrorCode,
    ProviderHealth,
    ProviderHealthStatus,
)
from app.models.search import InternalSearchResult, ProviderBucket, SearchRequest
from app.providers.base import BaseSearchProvider, make_provider_error

_log = get_logger(__name__)

_RESULT_RE = re.compile(
    r'class="result__title"[^>]*>.*?href="([^"]+)"[^>]*>(.*?)</a>.*?'
    r'class="result__snippet"[^>]*>(.*?)</span>',
    re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")


def _strip_tags(html: str) -> str:
    return unescape(_TAG_RE.sub("", html)).strip()


class DuckDuckGoProvider(BaseSearchProvider):
    """DuckDuckGo HTML search provider.

    Uses the public HTML endpoint — no API key needed.  Results are
    extracted via lightweight regex; suitable for fallback / development.
    Rate limits are not published by DDG; use conservatively.
    """

    def __init__(self, client: httpx.AsyncClient, base_url: str = "https://html.duckduckgo.com/html/") -> None:
        self._client = client
        self._base_url = base_url

    @property
    def provider_id(self) -> str:
        return "ddg"

    @property
    def display_name(self) -> str:
        return "DuckDuckGo"

    @property
    def description(self) -> str:
        return "DuckDuckGo HTML search — no API key required, suitable as a fallback provider."

    @property
    def requires_api_key(self) -> bool:
        return False

    @property
    def supported_languages(self) -> list[str]:
        return ["en", "de", "fr", "es", "it", "nl", "pl", "pt", "ru"]

    def is_available(self) -> bool:
        return True

    def get_capabilities(self) -> list[ProviderCapability]:
        return [
            ProviderCapability(
                vertical=Vertical.WEB,
                supports_safe_search=True,
                supports_time_range=False,
                supported_safe_search_values=list(SafeSearch),
                max_results=50,
            ),
        ]

    async def health(self) -> ProviderHealth:
        t0 = time.perf_counter()
        try:
            resp = await self._client.head(
                "https://html.duckduckgo.com/",
                headers={"User-Agent": "web-search-service/healthcheck"},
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

    async def search_web(self, request: SearchRequest) -> ProviderBucket:
        t0 = time.perf_counter()

        safe_map = {"off": "-2", "moderate": "-1", "strict": "1"}
        params = {
            "q": request.query,
            "kl": request.language,
            "kp": safe_map.get(request.safe_search.value, "-1"),
        }

        try:
            response = await self._client.post(
                self._base_url,
                data=params,
                headers={
                    "Accept": "text/html",
                    "User-Agent": (
                        "Mozilla/5.0 (compatible; web-search-service/0.1; "
                        "+https://github.com/web-search-service)"
                    ),
                },
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.warning("ddg timeout: %s", exc)
            err = make_provider_error(self.provider_id, ProviderErrorCode.TIMEOUT, f"Timeout: {exc}", retryable=True)
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)
        except httpx.HTTPStatusError as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.warning("ddg http error %s", exc.response.status_code)
            err = make_provider_error(self.provider_id, ProviderErrorCode.UPSTREAM_HTTP_ERROR, f"HTTP {exc.response.status_code}", http_status=exc.response.status_code)
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)
        except Exception as exc:  # noqa: BLE001
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.exception("ddg unexpected error")
            err = make_provider_error(self.provider_id, ProviderErrorCode.UNKNOWN, str(exc))
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)

        items = self._parse(response.text, request.max_results)
        elapsed = round((time.perf_counter() - t0) * 1000, 2)
        _log.debug("ddg returned %d results in %.0fms", len(items), elapsed)
        return ProviderBucket(
            provider_id=self.provider_id,
            items=items,
            elapsed_ms=elapsed,
        )

    def _parse(self, html: str, max_results: int) -> list[InternalSearchResult]:
        items: list[InternalSearchResult] = []
        for pos, m in enumerate(_RESULT_RE.finditer(html), start=1):
            if pos > max_results:
                break
            url = _strip_tags(m.group(1))
            title = _strip_tags(m.group(2))
            snippet = _strip_tags(m.group(3))
            if not url or not title:
                continue
            items.append(
                InternalSearchResult(
                    title=title,
                    url=url,
                    snippet=snippet,
                    displayed_url=url,
                    provider_rank=pos,
                )
            )
        return items


# ---------------------------------------------------------------------------
# DDGSProvider — JSON API adapter  (provider_id = "ddgs")
#
# Talks to a DDGS API server (e.g. ddgs-api / duckduckgo-search server)
# that exposes:
#   GET /search?q=...&max_results=...&safesearch=...&timelimit=...
#   GET /news?q=...&max_results=...&safesearch=...&timelimit=...
#   GET /images?q=...&max_results=...&safesearch=...
#
# Response format: JSON array of result objects.
# ---------------------------------------------------------------------------

# safe search values accepted by the DDGS API server
_DDGS_SAFE_MAP: dict[SafeSearch, str] = {
    SafeSearch.OFF: "off",
    SafeSearch.MODERATE: "moderate",
    SafeSearch.STRICT: "strict",
}

# time range values accepted by the DDGS API server (None = omit the param)
_DDGS_TIME_MAP: dict[TimeRange, str | None] = {
    TimeRange.NONE: None,
    TimeRange.DAY: "d",
    TimeRange.WEEK: "w",
    TimeRange.MONTH: "m",
    TimeRange.YEAR: "y",
}

# endpoint paths for each vertical
_DDGS_PATH_WEB = "/search"
_DDGS_PATH_NEWS = "/news"
_DDGS_PATH_IMAGES = "/images"

# health probe path
_DDGS_HEALTH_PATH = "/health"


def build_ddgs_params(
    query: str,
    safe_search: SafeSearch,
    time_range: TimeRange,
    max_results: int,
) -> dict[str, str | int]:
    """Translate canonical request fields into DDGS API query parameters.

    Module-level so it can be unit-tested without constructing a provider.
    """
    params: dict[str, str | int] = {
        "q": query,
        "max_results": max_results,
        "safesearch": _DDGS_SAFE_MAP.get(safe_search, "moderate"),
    }
    tr = _DDGS_TIME_MAP.get(time_range)
    if tr is not None:
        params["timelimit"] = tr
    return params


def _parse_ddgs_results(
    results: list[dict],
    max_results: int,
    vertical: str,
) -> list[InternalSearchResult]:
    """Map a DDGS JSON result list to InternalSearchResult objects.

    Field mapping:
      DDGS web:    title, href→url, body→snippet
      DDGS news:   title, url, body→snippet, date→published_at, source
      DDGS images: title, image→img_src (raw), thumbnail, url (page), width, height

    Rows without a usable url are skipped silently.
    Raw DDGS-specific fields go into InternalSearchResult.raw so they
    never leak into the public normalized schema.
    """
    items: list[InternalSearchResult] = []
    for pos, r in enumerate(results[:max_results], start=1):
        if not isinstance(r, dict):
            continue

        # Each vertical uses a different key for the canonical URL
        if vertical == "images":
            url = r.get("url", "")           # landing page
        elif vertical == "web":
            url = r.get("href", "")
        else:
            url = r.get("url", "")

        if not url:
            _log.debug("ddgs: skipping result at position %d — missing url", pos)
            continue

        raw: dict = {}
        if vertical == "images":
            for key in ("image", "thumbnail", "width", "height", "source"):
                if key in r:
                    raw[key] = r[key]

        items.append(
            InternalSearchResult(
                title=r.get("title", ""),
                url=url,
                snippet=r.get("body", ""),
                displayed_url=url,
                source=r.get("source", ""),
                published_at=_ddgs_parse_date(r.get("date")),
                thumbnail_url=r.get("thumbnail") or None,
                provider_rank=pos,
                raw=raw,
            )
        )
    return items


def _ddgs_parse_date(value: str | None) -> datetime | None:
    """Parse a DDGS date string (ISO 8601 or date-only) to a UTC datetime."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.rstrip("Z"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, AttributeError):
        return None


class DDGSProvider(BaseSearchProvider):
    """DDGS JSON API provider — preferred AUTO fallback after SearXNG.

    Requires a running DDGS API server (e.g. https://github.com/deedy5/ddgs
    or any compatible proxy) accessible at DDGS_BASE_URL.

    Supports web, news, and images verticals.
    Does not require an API key; auth is optional per-deployment.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        timeout_s: float = 30.0,
    ) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s

    # ──────────────────────────────────── identity ───────────────────────────

    @property
    def provider_id(self) -> str:
        return "ddgs"

    @property
    def display_name(self) -> str:
        return "DDGS"

    @property
    def description(self) -> str:
        return (
            "DuckDuckGo Search JSON API adapter — "
            "no API key required, used as AUTO fallback after SearXNG."
        )

    @property
    def requires_api_key(self) -> bool:
        return False

    @property
    def supported_languages(self) -> list[str]:
        return []  # DDGS accepts any language string; enforcement is upstream

    @property
    def rate_limit_per_minute(self) -> int | None:
        return None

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
        if not self._base_url:
            return ProviderHealth(
                provider_id=self.provider_id,
                status=ProviderHealthStatus.DOWN,
                available=False,
                last_error="DDGS_BASE_URL is not configured.",
            )
        t0 = time.perf_counter()
        try:
            resp = await self._client.get(
                f"{self._base_url}{_DDGS_HEALTH_PATH}",
                timeout=5.0,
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
            path=_DDGS_PATH_WEB,
            vertical="web",
            query=request.query,
            safe_search=request.safe_search,
            time_range=request.time_range,
            max_results=request.max_results,
            include_debug=request.include_debug,
        )

    async def search_news(self, request: NewsSearchRequest) -> ProviderBucket:
        return await self._query(
            path=_DDGS_PATH_NEWS,
            vertical="news",
            query=request.query,
            safe_search=request.safe_search,
            time_range=request.time_range,
            max_results=request.max_results,
            include_debug=request.include_debug,
        )

    async def search_images(self, request: ImageSearchRequest) -> ProviderBucket:
        return await self._query(
            path=_DDGS_PATH_IMAGES,
            vertical="images",
            query=request.query,
            safe_search=request.safe_search,
            time_range=TimeRange.NONE,       # images endpoint ignores time range
            max_results=request.max_results,
            include_debug=request.include_debug,
        )

    # ──────────────────────────────────── core HTTP ──────────────────────────

    async def _query(
        self,
        *,
        path: str,
        vertical: str,
        query: str,
        safe_search: SafeSearch,
        time_range: TimeRange,
        max_results: int,
        include_debug: bool,
    ) -> ProviderBucket:
        t0 = time.perf_counter()

        params = build_ddgs_params(query, safe_search, time_range, max_results)
        headers = {"Accept": "application/json"}

        # ── HTTP call ────────────────────────────────────────────────────────
        try:
            resp = await self._client.get(
                f"{self._base_url}{path}",
                params=params,
                headers=headers,
                timeout=self._timeout_s,
            )
            resp.raise_for_status()
        except httpx.TimeoutException as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.warning("ddgs timeout [%s]: %s", vertical, exc)
            err = make_provider_error(
                self.provider_id, ProviderErrorCode.TIMEOUT,
                f"Timeout after {self._timeout_s}s", retryable=True,
            )
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)
        except httpx.HTTPStatusError as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.warning("ddgs http %s [%s]", exc.response.status_code, vertical)
            err = make_provider_error(
                self.provider_id, ProviderErrorCode.UPSTREAM_HTTP_ERROR,
                f"HTTP {exc.response.status_code}",
                http_status=exc.response.status_code,
            )
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)
        except Exception as exc:  # noqa: BLE001
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.exception("ddgs unexpected error [%s]", vertical)
            err = make_provider_error(self.provider_id, ProviderErrorCode.UNKNOWN, str(exc))
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)

        # ── JSON decode ──────────────────────────────────────────────────────
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.error("ddgs malformed JSON [%s]: %s", vertical, exc)
            err = make_provider_error(
                self.provider_id, ProviderErrorCode.PARSE_ERROR,
                f"JSON decode failed: {exc}",
            )
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)

        # ── Schema guard ─────────────────────────────────────────────────────
        if not isinstance(data, list):
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.error("ddgs unexpected schema [%s]: expected list, got %s", vertical, type(data).__name__)
            err = make_provider_error(
                self.provider_id, ProviderErrorCode.PARSE_ERROR,
                f"Expected JSON array, got {type(data).__name__}",
            )
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)

        # ── Parse ────────────────────────────────────────────────────────────
        items = _parse_ddgs_results(data, max_results, vertical)
        elapsed = round((time.perf_counter() - t0) * 1000, 2)

        if not items:
            _log.info("ddgs [%s] empty result set for query=%r in %.0fms", vertical, query, elapsed)
        else:
            _log.debug("ddgs [%s] %d results in %.0fms", vertical, len(items), elapsed)

        return ProviderBucket(
            provider_id=self.provider_id,
            items=items,
            total_estimated=len(data),
            elapsed_ms=elapsed,
            raw_response={"results": data} if include_debug else None,
        )
