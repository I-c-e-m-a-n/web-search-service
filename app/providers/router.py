# ---------------------------------------------------------------------------
# providers/router.py — ProviderRouter: selects provider(s) for a request
#
# Routing rules:
#   Provider.AUTO  → ordered candidate list in preference priority:
#                    searxng → ddgs → brave → serper (web)
#                    searxng → ddgs           (news)
#                    searxng → ddgs           (images)
#                    SearchService walks this list and falls back on
#                    error or empty result set.
#   explicit id    → use only that provider; raise if disabled/unavailable
#
# The router is injected (not imported as a module global) so tests can
# substitute a fake registry without monkeypatching.
# ---------------------------------------------------------------------------
from __future__ import annotations

from app.core.errors import NoProvidersAvailableError, ProviderNotFoundError
from app.core.logging import get_logger
from app.models.enums import Provider, Vertical
from app.providers.base import BaseSearchProvider

_log = get_logger(__name__)

# Preferred AUTO order per vertical (index 0 = highest priority).
# All entries that are registered, available, and declare the vertical
# are returned as an ordered candidate list for sequential fallback.
_AUTO_PREFERENCE_WEB: list[str] = ["searxng", "ddgs", "brave", "serper"]
_AUTO_PREFERENCE_NEWS: list[str] = ["searxng", "ddgs"]
_AUTO_PREFERENCE_IMAGES: list[str] = ["searxng", "ddgs"]


class ProviderRouter:
    """Selects which provider(s) to use for a given request.

    Injected into SearchService so the service has no direct dependency on
    the global registry module.

    resolve(AUTO, vertical) → [primary]           (first viable candidate)
    resolve_with_fallback(AUTO, vertical) → [p1, p2, ...]   (all candidates)

    SearchService calls resolve_with_fallback for AUTO requests and tries
    each candidate in order, stopping at the first successful non-empty
    result.  This keeps fallback logic out of the API layer.
    """

    def __init__(self, providers: list[BaseSearchProvider]) -> None:
        self._providers: dict[str, BaseSearchProvider] = {
            p.provider_id: p for p in providers
        }

    # ──────────────────────────────────── public API ──────────────────────────

    def resolve(
        self,
        provider: Provider,
        vertical: Vertical = Vertical.WEB,
    ) -> list[BaseSearchProvider]:
        """Return [first viable provider] for the request.

        For AUTO: returns [primary_candidate] — the highest-priority provider
                  that is available and supports the vertical.
        For explicit: returns [that provider] or raises.

        Callers that need fallback should use resolve_with_fallback().
        """
        if provider == Provider.AUTO:
            candidates = self._candidates_auto(vertical)
            return [candidates[0]]
        return self._resolve_explicit(provider)

    def resolve_with_fallback(
        self,
        provider: Provider,
        vertical: Vertical = Vertical.WEB,
    ) -> list[BaseSearchProvider]:
        """Return all viable candidates in preference order.

        For AUTO: returns the full ordered candidate list so SearchService
                  can try each in sequence, falling back on error/empty.
        For explicit: returns [that provider] (no fallback; caller asked for
                      a specific provider, so failure should surface as error).
        """
        if provider == Provider.AUTO:
            return self._candidates_auto(vertical)
        return self._resolve_explicit(provider)

    def all_providers(self) -> list[BaseSearchProvider]:
        return list(self._providers.values())

    def enabled_providers(self) -> list[BaseSearchProvider]:
        return [p for p in self._providers.values() if p.is_available()]

    def get_by_id(self, provider_id: str) -> BaseSearchProvider | None:
        return self._providers.get(provider_id)

    # ──────────────────────────────────── private ────────────────────────────

    def _candidates_auto(self, vertical: Vertical) -> list[BaseSearchProvider]:
        """Return all available, capable providers in preference order.

        Raises NoProvidersAvailableError if no provider can serve the vertical.
        """
        preference = _preference_order(vertical)
        enabled = {p.provider_id: p for p in self._providers.values() if p.is_available()}

        candidates: list[BaseSearchProvider] = []

        # Walk the preference list first
        for pid in preference:
            if pid in enabled:
                p = enabled[pid]
                supported = {c.vertical for c in p.get_capabilities()}
                if vertical in supported:
                    candidates.append(p)

        # Append any remaining enabled providers not in the preference list
        preference_set = set(preference)
        for p in self._providers.values():
            if p.provider_id in preference_set:
                continue
            if not p.is_available():
                continue
            supported = {c.vertical for c in p.get_capabilities()}
            if vertical in supported:
                candidates.append(p)

        if not candidates:
            raise NoProvidersAvailableError(
                f"No provider is available for vertical='{vertical.value}'. "
                "Enable at least one provider that supports this vertical."
            )

        _log.debug(
            "router.auto: candidates=%s for vertical='%s'",
            [p.provider_id for p in candidates],
            vertical.value,
        )
        return candidates

    def _resolve_explicit(self, provider: Provider) -> list[BaseSearchProvider]:
        """Return [provider] or raise with a structured error."""
        pid = provider.value
        p = self._providers.get(pid)
        if p is None:
            raise ProviderNotFoundError(
                f"Provider '{pid}' is not registered. "
                f"Available: {list(self._providers)}"
            )
        if not p.is_available():
            raise NoProvidersAvailableError(
                f"Provider '{pid}' is registered but not available "
                "(missing credentials or disabled via config)."
            )
        return [p]


# ─────────────────────────────────────── helpers ─────────────────────────────

def _preference_order(vertical: Vertical) -> list[str]:
    if vertical == Vertical.NEWS:
        return _AUTO_PREFERENCE_NEWS
    if vertical == Vertical.IMAGES:
        return _AUTO_PREFERENCE_IMAGES
    return _AUTO_PREFERENCE_WEB
