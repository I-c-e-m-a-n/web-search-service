# ---------------------------------------------------------------------------
# providers/brave.py — Brave Search API provider
# ---------------------------------------------------------------------------
from __future__ import annotations

import time

import httpx

from app.core.logging import get_logger
from app.models.enums import SafeSearch, TimeRange, Vertical
from app.models.provider import (
    ProviderCapability,
    ProviderErrorCode,
    ProviderHealth,
    ProviderHealthStatus,
)
from app.models.search import InternalSearchResult, ProviderBucket, SearchRequest
from app.providers.base import BaseSearchProvider, make_provider_error

_log = get_logger(__name__)


class BraveSearchProvider(BaseSearchProvider):
    """Brave Search REST API provider.

    Requires a Brave Search API key (BRAVE_API_KEY env var).
    Docs: https://api.search.brave.com/app/documentation/web-search
    """

    def __init__(self, client: httpx.AsyncClient, api_key: str, base_url: str) -> None:
        self._client = client
        self._api_key = api_key
        self._base_url = base_url

    @property
    def provider_id(self) -> str:
        return "brave"

    @property
    def display_name(self) -> str:
        return "Brave Search"

    @property
    def description(self) -> str:
        return "Brave Search API — privacy-first, independent index."

    @property
    def supported_languages(self) -> list[str]:
        return ["en", "de", "fr", "es", "it", "nl", "pt", "ru", "ja", "zh"]

    @property
    def rate_limit_per_minute(self) -> int | None:
        return 60

    def is_available(self) -> bool:
        return bool(self._api_key)

    def get_capabilities(self) -> list[ProviderCapability]:
        return [
            ProviderCapability(
                vertical=Vertical.WEB,
                supports_safe_search=True,
                supports_time_range=True,
                supported_safe_search_values=list(SafeSearch),
                supported_time_range_values=list(TimeRange),
                max_results=100,
            ),
        ]

    async def health(self) -> ProviderHealth:
        if not self._api_key:
            return ProviderHealth(
                provider_id=self.provider_id,
                status=ProviderHealthStatus.DOWN,
                available=False,
                last_error="No API key configured.",
            )
        return ProviderHealth(
            provider_id=self.provider_id,
            status=ProviderHealthStatus.OK,
            available=True,
        )

    async def search_web(self, request: SearchRequest) -> ProviderBucket:
        t0 = time.perf_counter()

        safe_map = {"off": "off", "moderate": "moderate", "strict": "strict"}
        params: dict[str, str | int] = {
            "q": request.query,
            "count": request.max_results,
            "search_lang": request.language,
            "safesearch": safe_map.get(request.safe_search.value, "moderate"),
        }

        try:
            resp = await self._client.get(
                self._base_url,
                params=params,
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip",
                    "X-Subscription-Token": self._api_key,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        except httpx.TimeoutException as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            err = make_provider_error(self.provider_id, ProviderErrorCode.TIMEOUT, f"Timeout: {exc}", retryable=True)
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)
        except httpx.HTTPStatusError as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            if exc.response.status_code == 401:
                err = make_provider_error(self.provider_id, ProviderErrorCode.AUTH_FAILED, "Invalid API key", http_status=401)
            else:
                err = make_provider_error(self.provider_id, ProviderErrorCode.UPSTREAM_HTTP_ERROR, f"HTTP {exc.response.status_code}", http_status=exc.response.status_code)
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)
        except Exception as exc:  # noqa: BLE001
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.exception("brave unexpected error")
            err = make_provider_error(self.provider_id, ProviderErrorCode.UNKNOWN, str(exc))
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)

        items = self._parse(data, request.max_results)
        elapsed = round((time.perf_counter() - t0) * 1000, 2)
        _log.debug("brave returned %d results in %.0fms", len(items), elapsed)
        return ProviderBucket(
            provider_id=self.provider_id,
            items=items,
            total_estimated=data.get("web", {}).get("totalCount"),
            elapsed_ms=elapsed,
            raw_response=data if request.include_debug else None,
        )

    def _parse(self, data: dict, max_results: int) -> list[InternalSearchResult]:
        items: list[InternalSearchResult] = []
        for pos, r in enumerate(data.get("web", {}).get("results", [])[:max_results], start=1):
            items.append(
                InternalSearchResult(
                    title=r.get("title", ""),
                    url=r.get("url", ""),
                    snippet=r.get("description", ""),
                    displayed_url=r.get("profile", {}).get("url", r.get("url", "")),
                    provider_rank=pos,
                    raw={"age": r.get("age")},
                )
            )
        return items
