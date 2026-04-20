# ---------------------------------------------------------------------------
# providers/serper.py — Serper.dev (Google Search) provider
# ---------------------------------------------------------------------------
from __future__ import annotations

import time

import httpx

from app.core.logging import get_logger
from app.models.enums import Vertical
from app.models.provider import (
    ProviderCapability,
    ProviderErrorCode,
    ProviderHealth,
    ProviderHealthStatus,
)
from app.models.search import InternalSearchResult, ProviderBucket, SearchRequest
from app.providers.base import BaseSearchProvider, make_provider_error

_log = get_logger(__name__)


class SerperProvider(BaseSearchProvider):
    """Serper.dev Google Search API provider.

    Requires a Serper API key (SERPER_API_KEY env var).
    Docs: https://serper.dev/
    """

    def __init__(self, client: httpx.AsyncClient, api_key: str, base_url: str) -> None:
        self._client = client
        self._api_key = api_key
        self._base_url = base_url

    @property
    def provider_id(self) -> str:
        return "serper"

    @property
    def display_name(self) -> str:
        return "Serper (Google)"

    @property
    def description(self) -> str:
        return "Serper.dev Google Search API — fast, low-cost Google SERP data."

    @property
    def supported_languages(self) -> list[str]:
        return ["en", "de", "fr", "es", "it", "nl", "pt", "ru", "ja", "zh", "ar"]

    @property
    def rate_limit_per_minute(self) -> int | None:
        return 100

    def is_available(self) -> bool:
        return bool(self._api_key)

    def get_capabilities(self) -> list[ProviderCapability]:
        return [
            ProviderCapability(
                vertical=Vertical.WEB,
                supports_safe_search=False,
                supports_time_range=False,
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

        payload = {
            "q": request.query,
            "num": request.max_results,
            "hl": request.language,
        }

        try:
            resp = await self._client.post(
                self._base_url,
                json=payload,
                headers={
                    "X-API-KEY": self._api_key,
                    "Content-Type": "application/json",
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
            err = make_provider_error(self.provider_id, ProviderErrorCode.UPSTREAM_HTTP_ERROR, f"HTTP {exc.response.status_code}", http_status=exc.response.status_code)
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)
        except Exception as exc:  # noqa: BLE001
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            _log.exception("serper unexpected error")
            err = make_provider_error(self.provider_id, ProviderErrorCode.UNKNOWN, str(exc))
            return ProviderBucket(provider_id=self.provider_id, elapsed_ms=elapsed, error=err.message, provider_error=err)

        items = self._parse(data, request.max_results)
        elapsed = round((time.perf_counter() - t0) * 1000, 2)
        _log.debug("serper returned %d results in %.0fms", len(items), elapsed)
        return ProviderBucket(
            provider_id=self.provider_id,
            items=items,
            elapsed_ms=elapsed,
            raw_response=data if request.include_debug else None,
        )

    def _parse(self, data: dict, max_results: int) -> list[InternalSearchResult]:
        items: list[InternalSearchResult] = []
        for pos, r in enumerate(data.get("organic", [])[:max_results], start=1):
            items.append(
                InternalSearchResult(
                    title=r.get("title", ""),
                    url=r.get("link", ""),
                    snippet=r.get("snippet", ""),
                    displayed_url=r.get("displayedLink", r.get("link", "")),
                    provider_rank=pos,
                    raw={"serper_position": r.get("position")},
                )
            )
        return items
