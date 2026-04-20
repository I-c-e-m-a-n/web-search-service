# ---------------------------------------------------------------------------
# services/search_service.py — orchestrates provider selection, fan-out, ranking,
#                            with caching, retry, and circuit breaker resilience.
#
# SearchService depends on ProviderRouter (injected), not on the global
# registry module.  This allows tests to pass a fake router without any
# monkeypatching.
#
# Production wiring: SearchService.from_registry(settings) builds the service
# using the live registry, called once from the API layer.
#
# Vertical methods:
#   execute()        — web search  (POST /v1/search/web)
#   execute_news()   — news search (POST /v1/search/news)
#   execute_images() — image search (POST /v1/search/images)
#
# Resilience features:
#   - In-memory TTL cache per vertical with stale fallback
#   - Retry with exponential backoff and jitter for transient failures
#   - Circuit breaker per provider to prevent cascading failures
#   - Bounded concurrency for provider requests
#
# Domain filtering (allow/block) is applied after ranking in all three paths.
# ---------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Callable, Coroutine

from app.core.config import Settings
from app.core.errors import AllProvidersFailed
from app.core.logging import get_logger
from app.models.common import DebugInfo, NormalizedResult, ResponseError, SearchEnvelope
from app.models.enums import Provider, Vertical
from app.models.images import ImageResult, ImageSearchMeta, ImageSearchRequest
from app.models.news import NewsSearchMeta, NewsSearchRequest
from app.models.search import SearchRequest, WebSearchMeta
from app.providers.base import BaseSearchProvider
from app.providers.router import ProviderRouter
from app.ranking.merger import merge_and_rank
from app.services.cache import CacheEntry, CacheService, get_cache_service
from app.services.domain_filter import apply_domain_filters
from app.services.resilience import (
    CircuitBreaker,
    CircuitBreakerRegistry,
    ConcurrencyLimiter,
    RetryConfig,
    get_circuit_breaker_registry,
    get_concurrency_limiter,
    retry_with_backoff,
)

_log = get_logger(__name__)


class SearchService:
    """Orchestrates provider selection, fan-out, merging, ranking with resilience.

    Dependency injection contract:
        router   — ProviderRouter instance
        settings — Settings instance
        cache    — CacheService for result caching
        circuits — CircuitBreakerRegistry per provider
        limiter  — ConcurrencyLimiter for bounded parallelism

    Use SearchService(router, settings, cache, circuits, limiter) in tests.
    Use SearchService.from_registry(settings) in production.
    """

    def __init__(
        self,
        router: ProviderRouter,
        settings: Settings,
        cache: CacheService | None = None,
        circuits: CircuitBreakerRegistry | None = None,
        limiter: ConcurrencyLimiter | None = None,
    ) -> None:
        self._router = router
        self._settings = settings
        self._cache = cache
        self._circuits = circuits
        self._limiter = limiter

    @classmethod
    def from_registry(cls, settings: Settings) -> "SearchService":
        """Build a SearchService wired to the live global registry with resilience."""
        from app.providers import registry

        router = registry.build_router()
        cache = get_cache_service(settings)
        circuits = get_circuit_breaker_registry()
        limiter = get_concurrency_limiter(settings.resilience_max_concurrent_requests)
        
        # Configure circuit breaker defaults from settings
        from app.services.resilience import CircuitBreakerConfig
        circuits.set_config(CircuitBreakerConfig(
            failure_threshold=settings.resilience_circuit_failure_threshold,
            open_duration_seconds=settings.resilience_circuit_open_duration_seconds,
        ))
        
        return cls(
            router=router,
            settings=settings,
            cache=cache,
            circuits=circuits,
            limiter=limiter,
        )

    # ──────────────────────────────────── web ─────────────────────────────────

    async def execute(self, request: SearchRequest, request_id: str) -> SearchEnvelope:
        """Execute a web search with caching, retry, and circuit breaker."""
        # Try fresh cache
        if self._cache:
            if cache_entry := self._cache.get_web_search(request):
                _log.debug("web_search.cache_hit", extra={"request_id": request_id})
                return cache_entry.value

        # Execute with fallback
        try:
            merged, attempted, winning_bucket = await self._fan_out(
                request=request,
                request_id=request_id,
                vertical=Vertical.WEB,
                call=lambda p: p.search_web(request),
            )

            merged = apply_domain_filters(
                merged,
                blocked_domains=request.blocked_domains,
                domain_allowlist=request.domain_allowlist,
            )

            provider_used, succeeded, failed = _bucket_stats(attempted, winning_bucket)

            meta = WebSearchMeta(
                vertical=Vertical.WEB,
                query=request.query,
                language=request.language,
                safe_search=request.safe_search,
                time_range=request.time_range,
                region=request.region,
                providers_queried=[b.provider_id for b in attempted],
                providers_succeeded=succeeded,
                providers_failed=failed,
                total_results=len(merged),
                timestamp=datetime.now(tz=timezone.utc),
            )
            result = _build_envelope(request_id, provider_used, attempted, merged, meta, request.include_debug)
            
            # Cache successful result
            if self._cache:
                self._cache.set_web_search(request, result)
            
            return result
            
        except AllProvidersFailed:
            # Try stale cache on failure
            if self._cache and self._settings.cache_stale_on_failure:
                if stale_entry := self._cache.get_web_search_stale(request):
                    _log.warning(
                        "web_search.stale_cache_fallback",
                        extra={"request_id": request_id, "age_seconds": stale_entry.age_seconds},
                    )
                    return stale_entry.value
            raise

    # ──────────────────────────────────── news ────────────────────────────────

    async def execute_news(self, request: NewsSearchRequest, request_id: str) -> SearchEnvelope:
        """Execute a news search with caching, retry, and circuit breaker."""
        # Try fresh cache
        if self._cache:
            if cache_entry := self._cache.get_news_search(request):
                _log.debug("news_search.cache_hit", extra={"request_id": request_id})
                return cache_entry.value

        try:
            merged, attempted, winning_bucket = await self._fan_out(
                request=request,
                request_id=request_id,
                vertical=Vertical.NEWS,
                call=lambda p: p.search_news(request),
            )

            merged = apply_domain_filters(
                merged,
                blocked_domains=request.blocked_domains,
                domain_allowlist=request.domain_allowlist,
            )

            provider_used, succeeded, failed = _bucket_stats(attempted, winning_bucket)

            meta = NewsSearchMeta(
                vertical=Vertical.NEWS,
                query=request.query,
                language=request.language,
                safe_search=request.safe_search,
                time_range=request.time_range,
                region=request.region,
                providers_queried=[b.provider_id for b in attempted],
                providers_succeeded=succeeded,
                providers_failed=failed,
                total_results=len(merged),
                timestamp=datetime.now(tz=timezone.utc),
            )
            result = _build_envelope(request_id, provider_used, attempted, merged, meta, request.include_debug)
            
            if self._cache:
                self._cache.set_news_search(request, result)
            
            return result
            
        except AllProvidersFailed:
            if self._cache and self._settings.cache_stale_on_failure:
                if stale_entry := self._cache.get_news_search_stale(request):
                    _log.warning(
                        "news_search.stale_cache_fallback",
                        extra={"request_id": request_id, "age_seconds": stale_entry.age_seconds},
                    )
                    return stale_entry.value
            raise

    # ──────────────────────────────────── images ──────────────────────────────

    async def execute_images(self, request: ImageSearchRequest, request_id: str) -> SearchEnvelope:
        """Execute an image search with caching, retry, and circuit breaker."""
        # Try fresh cache
        if self._cache:
            if cache_entry := self._cache.get_image_search(request):
                _log.debug("image_search.cache_hit", extra={"request_id": request_id})
                return cache_entry.value

        try:
            merged, attempted, winning_bucket = await self._fan_out(
                request=request,
                request_id=request_id,
                vertical=Vertical.IMAGES,
                call=lambda p: p.search_images(request),
            )

            merged = apply_domain_filters(
                merged,
                blocked_domains=request.blocked_domains,
                domain_allowlist=request.domain_allowlist,
            )

            image_items = _promote_to_image_results(merged, attempted)

            provider_used, succeeded, failed = _bucket_stats(attempted, winning_bucket)

            meta = ImageSearchMeta(
                vertical=Vertical.IMAGES,
                query=request.query,
                language=request.language,
                safe_search=request.safe_search,
                time_range=request.time_range,
                region=request.region,
                providers_queried=[b.provider_id for b in attempted],
                providers_succeeded=succeeded,
                providers_failed=failed,
                total_results=len(image_items),
                timestamp=datetime.now(tz=timezone.utc),
            )
            result = _build_envelope(request_id, provider_used, attempted, image_items, meta, request.include_debug)
            
            if self._cache:
                self._cache.set_image_search(request, result)
            
            return result
            
        except AllProvidersFailed:
            if self._cache and self._settings.cache_stale_on_failure:
                if stale_entry := self._cache.get_image_search_stale(request):
                    _log.warning(
                        "image_search.stale_cache_fallback",
                        extra={"request_id": request_id, "age_seconds": stale_entry.age_seconds},
                    )
                    return stale_entry.value
            raise

    # ──────────────────────────────────── shared fan-out ──────────────────────

    async def _fan_out(
        self,
        *,
        request: Any,
        request_id: str,
        vertical: Vertical,
        call: Callable[[BaseSearchProvider], Coroutine],
    ):
        """Sequential fallback fan-out with circuit breaker, retry, and concurrency limit.

        Returns (merged_results, attempted_buckets, winning_bucket).
        Raises AllProvidersFailed when every candidate errors or returns empty.
        """
        t0 = time.perf_counter()

        candidates = self._router.resolve_with_fallback(request.provider, vertical=vertical)

        _log.info(
            "search.start",
            extra={
                "request_id": request_id,
                "vertical": vertical.value,
                "query": request.query,
                "candidates": [p.provider_id for p in candidates],
                "max_results": request.max_results,
            },
        )

        winning_bucket = None
        attempted: list = []

        for provider in candidates:
            provider_id = provider.provider_id
            
            # Check circuit breaker
            if self._circuits:
                cb = self._circuits.get(provider_id)
                if not cb.can_execute():
                    _log.warning(
                        "search.provider_circuit_open",
                        extra={"request_id": request_id, "provider": provider_id},
                    )
                    from app.providers.base import ProviderBucket
                    bucket = ProviderBucket(
                        provider_id=provider_id,
                        items=[],
                        error=f"Circuit breaker open for {provider_id}",
                    )
                    attempted.append(bucket)
                    continue

            # Execute with bounded concurrency, retry, and circuit breaker tracking
            bucket = await self._execute_provider(
                provider=provider,
                call=call,
                request_id=request_id,
            )
            attempted.append(bucket)

            if bucket.error is not None:
                _log.warning(
                    "search.provider_failed",
                    extra={
                        "request_id": request_id,
                        "provider": provider_id,
                        "error": bucket.error,
                    },
                )
                continue

            if not bucket.items:
                _log.info(
                    "search.provider_empty",
                    extra={"request_id": request_id, "provider": provider_id},
                )
                continue

            winning_bucket = bucket
            _log.debug(
                "search.provider_won",
                extra={"request_id": request_id, "provider": provider_id},
            )
            break

        succeeded = [b.provider_id for b in attempted if b.error is None and b.items]

        if winning_bucket is None and not succeeded:
            raise AllProvidersFailed(
                f"All providers failed or returned empty for vertical='{vertical.value}': "
                f"{', '.join(p.provider_id for p in candidates)}"
            )

        rank_buckets = [winning_bucket] if winning_bucket else attempted
        merged = merge_and_rank(rank_buckets, self._settings, request.max_results, vertical=vertical)

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        _log.info(
            "search.done",
            extra={
                "request_id": request_id,
                "vertical": vertical.value,
                "result_count": len(merged),
                "elapsed_ms": elapsed_ms,
            },
        )

        return merged, attempted, winning_bucket

    async def _execute_provider(
        self,
        provider: BaseSearchProvider,
        call: Callable[[BaseSearchProvider], Coroutine],
        request_id: str,
    ):
        """Execute a single provider with concurrency limit, retry, and circuit breaker tracking.
        
        Returns a ProviderBucket (success or failure).
        """
        provider_id = provider.provider_id
        
        # Acquire concurrency slot
        if self._limiter:
            await self._limiter.acquire()
        
        try:
            # Execute with retry
            retry_config = RetryConfig(
                max_attempts=self._settings.resilience_retry_max_attempts,
                base_delay_seconds=self._settings.resilience_retry_base_delay_seconds,
            )
            
            async def _call_with_retry():
                return await call(provider)
            
            try:
                bucket = await retry_with_backoff(
                    _call_with_retry,
                    config=retry_config,
                    operation_name="provider.call",
                    context={"request_id": request_id, "provider": provider_id},
                )
                
                # Record success in circuit breaker
                if self._circuits:
                    self._circuits.get(provider_id).record_success()
                
                return bucket
                
            except Exception as exc:
                # Record failure in circuit breaker
                if self._circuits:
                    self._circuits.get(provider_id).record_failure()
                
                # Return error bucket
                from app.providers.base import ProviderBucket
                return ProviderBucket(
                    provider_id=provider_id,
                    items=[],
                    error=str(exc),
                )
        finally:
            if self._limiter:
                self._limiter.release()


# ─────────────────────────────────────── helpers ─────────────────────────────

def _to_provider_enum(provider_id: str) -> Provider:
    try:
        return Provider(provider_id)
    except ValueError:
        return Provider.AUTO


def _error_code(bucket) -> str:
    """Extract a machine-readable code from a ProviderBucket error."""
    if bucket.provider_error is not None:
        return bucket.provider_error.code.value
    return "PROVIDER_ERROR"


def _bucket_stats(attempted: list, winning_bucket) -> tuple[Provider, list[str], list[str]]:
    """Compute provider_used, succeeded, failed from attempted buckets."""
    succeeded = [b.provider_id for b in attempted if b.error is None and b.items]
    failed = [b.provider_id for b in attempted if b.error is not None]
    provider_used = _to_provider_enum(
        winning_bucket.provider_id if winning_bucket else (succeeded[0] if succeeded else "unknown")
    )
    return provider_used, succeeded, failed


def _build_envelope(
    request_id: str,
    provider_used: Provider,
    attempted: list,
    data: list,
    meta,
    include_debug: bool,
) -> SearchEnvelope:
    """Assemble the final SearchEnvelope from parts."""
    errors = [
        ResponseError(
            code=_error_code(b),
            message=b.error or "",
            provider=_to_provider_enum(b.provider_id),
        )
        for b in attempted
        if b.error
    ]

    debug: DebugInfo | None = None
    if include_debug:
        debug = DebugInfo(
            provider_raw=[
                {"provider_id": b.provider_id, "raw": b.raw_response}
                for b in attempted
                if b.raw_response is not None
            ],
            provider_timings_ms={b.provider_id: b.elapsed_ms for b in attempted},
        )

    return SearchEnvelope(
        request_id=request_id,
        provider_used=provider_used,
        took_ms=sum(b.elapsed_ms for b in attempted),
        meta=meta,
        data=data,
        errors=errors,
        debug=debug,
    )


def _promote_to_image_results(
    normalized: list[NormalizedResult],
    attempted: list,
) -> list[ImageResult]:
    """Promote NormalizedResult items to ImageResult.

    image_url: sourced from InternalSearchResult.raw["image"] (DDGS) or
               raw["img_src"] (SearXNG), falling back to thumbnail_url then url.
    width/height: sourced from raw when available.
    """
    # Build a url → raw dict from the winning bucket's items for raw-field access
    raw_by_url: dict[str, dict] = {}
    for bucket in attempted:
        if bucket.error is None and bucket.items:
            for item in bucket.items:
                raw_by_url[item.url] = item.raw
            break  # only first successful bucket contributes raw fields

    results: list[ImageResult] = []
    for r in normalized:
        raw = raw_by_url.get(r.url, {})
        image_url = (
            raw.get("image")        # DDGS: direct image URL
            or raw.get("img_src")   # SearXNG: direct image URL
            or r.thumbnail_url
            or r.url
        )
        results.append(
            ImageResult(
                rank=r.rank,
                title=r.title,
                url=r.url,
                display_url=r.display_url,
                snippet=r.snippet,
                source=r.source,
                published_at=r.published_at,
                language=r.language,
                thumbnail_url=r.thumbnail_url,
                score=r.score,
                provider_rank=r.provider_rank,
                image_url=image_url or "",
                width=raw.get("width"),
                height=raw.get("height"),
            )
        )
    return results
