# ---------------------------------------------------------------------------
# providers/registry.py — provider registry: build, store, and look up providers
#
# The global _registry is populated once at startup by build_registry().
# All searches go through a ProviderRouter (see providers/router.py), which
# is built from the registry contents via build_router().
#
# Tests that need a specific provider set should construct ProviderRouter
# directly — they do not need to touch this module.
# ---------------------------------------------------------------------------
from __future__ import annotations

from app.core.logging import get_logger
from app.providers.base import BaseSearchProvider

_log = get_logger(__name__)

_registry: dict[str, BaseSearchProvider] = {}


def build_registry(settings: object, http_client: object) -> None:
    """Instantiate enabled providers and populate the global registry.

    Called once during app startup after the HTTP client is ready.
    Registration order determines priority when two providers tie in routing.
    """
    from app.core.config import Settings
    from app.providers.brave import BraveSearchProvider
    from app.providers.ddg import DDGSProvider, DuckDuckGoProvider
    from app.providers.searxng import SearXNGProvider
    from app.providers.serper import SerperProvider

    assert isinstance(settings, Settings)

    _registry.clear()

    # SearXNG first — preferred for AUTO routing
    if getattr(settings, "provider_searxng_enabled", False):
        provider = SearXNGProvider(
            client=http_client,
            base_url=getattr(settings, "searxng_base_url", ""),
            api_key=getattr(settings, "searxng_api_key", ""),
            timeout_s=getattr(settings, "http_timeout_total_s", 30.0),
        )
        _registry["searxng"] = provider
        _log.info("provider registered: searxng (available=%s)", provider.is_available())

    # DDGS JSON API — AUTO fallback after SearXNG
    if getattr(settings, "provider_ddgs_enabled", False):
        provider = DDGSProvider(
            client=http_client,
            base_url=getattr(settings, "ddgs_base_url", ""),
            timeout_s=getattr(settings, "http_timeout_total_s", 30.0),
        )
        _registry["ddgs"] = provider
        _log.info("provider registered: ddgs (available=%s)", provider.is_available())

    if settings.provider_ddg_enabled:
        _registry["ddg"] = DuckDuckGoProvider(client=http_client, base_url=settings.ddg_search_url)
        _log.info("provider registered: ddg")

    if settings.provider_brave_enabled:
        provider = BraveSearchProvider(
            client=http_client,
            api_key=settings.brave_api_key,
            base_url=settings.brave_search_url,
        )
        _registry["brave"] = provider
        _log.info("provider registered: brave (available=%s)", provider.is_available())

    if settings.provider_serper_enabled:
        provider = SerperProvider(
            client=http_client,
            api_key=settings.serper_api_key,
            base_url=settings.serper_search_url,
        )
        _registry["serper"] = provider
        _log.info("provider registered: serper (available=%s)", provider.is_available())


def build_router() -> "ProviderRouter":
    """Build a ProviderRouter from the current registry contents.

    Called after build_registry() to produce the injectable router object.
    """
    from app.providers.router import ProviderRouter

    return ProviderRouter(providers=list(_registry.values()))


def get_all() -> list[BaseSearchProvider]:
    return list(_registry.values())


def get_enabled() -> list[BaseSearchProvider]:
    return [p for p in _registry.values() if p.is_available()]


def get_by_id(provider_id: str) -> BaseSearchProvider | None:
    return _registry.get(provider_id)
