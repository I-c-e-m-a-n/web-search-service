# ---------------------------------------------------------------------------
# providers/base.py — SearchProvider protocol (abstract base class)
#
# Every provider adapter must subclass BaseSearchProvider and implement:
#   search_web      — web search (required)
#   search_news     — news search (optional, default raises UNSUPPORTED_VERTICAL)
#   search_images   — image search (optional, default raises UNSUPPORTED_VERTICAL)
#   health          — live health probe (required)
#   capabilities    — declare what this provider can do (required)
#
# The legacy `search()` shim is kept so the existing fan-out code continues
# to compile; it delegates to search_web.  It will be removed once all call
# sites migrate to the vertical-specific methods.
# ---------------------------------------------------------------------------
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.news import NewsSearchRequest
    from app.models.images import ImageSearchRequest
    from app.models.search import SearchRequest, ProviderBucket
    from app.models.provider import ProviderCapability, ProviderHealth, ProviderInfo

from app.models.provider import ProviderErrorCode, ProviderError


class BaseSearchProvider(ABC):
    """Abstract base for all search provider adapters.

    Separation of concerns:
    - Adapters translate requests → provider HTTP → ProviderBucket.
    - Normalisation / dedup / ranking happen in the ranking layer.
    - The provider router (providers/router.py) selects which adapter to use.

    Implementors MUST override: provider_id, display_name, description,
    is_available, search_web, health, get_capabilities.

    Implementors MAY override: search_news, search_images, requires_api_key,
    supported_languages, rate_limit_per_minute.
    """

    # ──────────────────────────────────── identity ───────────────────────────

    @property
    @abstractmethod
    def provider_id(self) -> str:
        """Stable machine-readable identifier, e.g. 'ddg', 'searxng'."""

    @property
    @abstractmethod
    def display_name(self) -> str:
        """Human-readable name for /v1/providers."""

    @property
    @abstractmethod
    def description(self) -> str:
        """One-line description of the provider."""

    @property
    def requires_api_key(self) -> bool:
        return True

    @property
    def supported_languages(self) -> list[str]:
        return []

    @property
    def rate_limit_per_minute(self) -> int | None:
        return None

    # ──────────────────────────────────── availability ───────────────────────

    @abstractmethod
    def is_available(self) -> bool:
        """Return True when the provider is properly configured and usable."""

    # ──────────────────────────────────── capabilities ───────────────────────

    @abstractmethod
    def get_capabilities(self) -> "list[ProviderCapability]":
        """Declare which verticals this provider supports and with what options."""

    # ──────────────────────────────────── health ─────────────────────────────

    @abstractmethod
    async def health(self) -> "ProviderHealth":
        """Return a live health snapshot for this provider.

        Implementations should:
        - Perform a cheap connectivity probe when possible.
        - Never raise; return ProviderHealthStatus.DOWN on any error.
        - Populate latency_ms from the probe round-trip time.
        """

    # ──────────────────────────────────── search verticals ───────────────────

    @abstractmethod
    async def search_web(self, request: "SearchRequest") -> "ProviderBucket":
        """Execute a web search.

        Implementations must:
        - Never raise; capture errors into ProviderBucket.provider_error.
        - Respect request.max_results.
        - Populate ProviderBucket.elapsed_ms.
        """

    async def search_news(self, request: "NewsSearchRequest") -> "ProviderBucket":
        """Execute a news search.  Default: unsupported — returns error bucket."""
        return _unsupported_bucket(self.provider_id, "search_news")

    async def search_images(self, request: "ImageSearchRequest") -> "ProviderBucket":
        """Execute an image search.  Default: unsupported — returns error bucket."""
        return _unsupported_bucket(self.provider_id, "search_images")

    # ──────────────────────────────────── legacy shim ────────────────────────

    async def search(self, request: "SearchRequest") -> "ProviderBucket":
        """Shim: delegates to search_web.  Kept for backward compatibility."""
        return await self.search_web(request)

    # ──────────────────────────────────── info helper ────────────────────────

    def get_info(self) -> "ProviderInfo":
        from app.models.provider import ProviderInfo, ProviderStatus

        status = ProviderStatus.ENABLED if self.is_available() else (
            ProviderStatus.NO_CREDENTIALS if self.requires_api_key else ProviderStatus.DISABLED
        )
        caps = self.get_capabilities()
        return ProviderInfo(
            id=self.provider_id,
            name=self.display_name,
            description=self.description,
            status=status,
            requires_api_key=self.requires_api_key,
            supported_languages=self.supported_languages,
            supports_safe_search=any(c.supports_safe_search for c in caps),
            rate_limit_per_minute=self.rate_limit_per_minute,
            provider_capabilities=caps,
            capabilities=[c.vertical.value for c in caps],
        )


# ─────────────────────────────────────── helpers ─────────────────────────────

def _unsupported_bucket(provider_id: str, method: str) -> "ProviderBucket":
    """Return an error ProviderBucket for unsupported vertical calls."""
    from app.models.search import ProviderBucket

    err = ProviderError(
        provider_id=provider_id,
        code=ProviderErrorCode.UNSUPPORTED_VERTICAL,
        message=f"Provider '{provider_id}' does not support {method}.",
        retryable=False,
    )
    return ProviderBucket(
        provider_id=provider_id,
        error=err.message,
        provider_error=err,
        elapsed_ms=0.0,
    )


def make_provider_error(
    provider_id: str,
    code: ProviderErrorCode,
    message: str,
    *,
    retryable: bool = False,
    http_status: int | None = None,
) -> ProviderError:
    """Convenience factory for ProviderError — use inside provider adapters."""
    return ProviderError(
        provider_id=provider_id,
        code=code,
        message=message,
        retryable=retryable,
        http_status=http_status,
    )
