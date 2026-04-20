# ---------------------------------------------------------------------------
# tests/unit/test_provider_router.py
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest

from app.core.errors import NoProvidersAvailableError, ProviderNotFoundError
from app.models.enums import Provider, Vertical
from app.models.provider import ProviderCapability, ProviderHealth, ProviderHealthStatus
from app.models.search import ProviderBucket, SearchRequest
from app.providers.base import BaseSearchProvider
from app.providers.router import ProviderRouter


# ─────────────────────────────────────── fakes ───────────────────────────────

class FakeProvider(BaseSearchProvider):
    """Minimal stub for routing tests — no real HTTP."""

    def __init__(
        self,
        pid: str,
        available: bool = True,
        verticals: list[Vertical] | None = None,
    ) -> None:
        self._pid = pid
        self._available = available
        self._verticals = verticals or [Vertical.WEB]

    @property
    def provider_id(self) -> str:
        return self._pid

    @property
    def display_name(self) -> str:
        return self._pid.upper()

    @property
    def description(self) -> str:
        return f"Fake provider {self._pid}"

    @property
    def requires_api_key(self) -> bool:
        return False

    def is_available(self) -> bool:
        return self._available

    def get_capabilities(self) -> list[ProviderCapability]:
        return [ProviderCapability(vertical=v) for v in self._verticals]

    async def health(self) -> ProviderHealth:
        return ProviderHealth(
            provider_id=self._pid,
            status=ProviderHealthStatus.OK if self._available else ProviderHealthStatus.DOWN,
            available=self._available,
        )

    async def search_web(self, request: SearchRequest) -> ProviderBucket:
        return ProviderBucket(provider_id=self._pid, items=[])


def _router(*providers: FakeProvider) -> ProviderRouter:
    return ProviderRouter(providers=list(providers))


# ─────────────────────────────────────── AUTO routing ────────────────────────

def test_auto_prefers_searxng_over_ddg():
    searxng = FakeProvider("searxng")
    ddg = FakeProvider("ddg")
    router = _router(ddg, searxng)  # registration order shouldn't matter
    result = router.resolve(Provider.AUTO, Vertical.WEB)
    assert len(result) == 1
    assert result[0].provider_id == "searxng"


def test_auto_falls_back_to_ddg_when_searxng_unavailable():
    searxng = FakeProvider("searxng", available=False)
    ddg = FakeProvider("ddg")
    router = _router(searxng, ddg)
    result = router.resolve(Provider.AUTO, Vertical.WEB)
    assert result[0].provider_id == "ddg"


def test_auto_raises_when_no_provider_available():
    ddg = FakeProvider("ddg", available=False)
    router = _router(ddg)
    with pytest.raises(NoProvidersAvailableError):
        router.resolve(Provider.AUTO, Vertical.WEB)


def test_auto_raises_when_no_provider_supports_vertical():
    # DDG only supports WEB, not IMAGES
    ddg = FakeProvider("ddg", verticals=[Vertical.WEB])
    router = _router(ddg)
    with pytest.raises(NoProvidersAvailableError):
        router.resolve(Provider.AUTO, Vertical.IMAGES)


def test_auto_selects_searxng_for_news():
    searxng = FakeProvider("searxng", verticals=[Vertical.WEB, Vertical.NEWS])
    ddg = FakeProvider("ddg", verticals=[Vertical.WEB])
    router = _router(searxng, ddg)
    result = router.resolve(Provider.AUTO, Vertical.NEWS)
    assert result[0].provider_id == "searxng"


def test_auto_images_skips_ddg_uses_searxng():
    searxng = FakeProvider("searxng", verticals=[Vertical.WEB, Vertical.IMAGES])
    ddg = FakeProvider("ddg", verticals=[Vertical.WEB])
    router = _router(searxng, ddg)
    result = router.resolve(Provider.AUTO, Vertical.IMAGES)
    assert result[0].provider_id == "searxng"


# ─────────────────────────────────────── explicit routing ────────────────────

def test_explicit_provider_returns_that_provider():
    # Provider.SEARXNG has value "searxng" — register a fake with that exact id
    searxng = FakeProvider("searxng")
    ddg = FakeProvider("ddg")
    router = _router(searxng, ddg)
    result = router.resolve(Provider.SEARXNG, Vertical.WEB)
    assert len(result) == 1
    assert result[0].provider_id == "searxng"


def test_explicit_unregistered_raises_not_found():
    ddg = FakeProvider("ddg")
    router = _router(ddg)
    with pytest.raises(ProviderNotFoundError):
        router.resolve(Provider.SEARXNG, Vertical.WEB)


def test_explicit_unavailable_raises_no_providers():
    # searxng is a registered Provider enum value — register it as unavailable
    searxng_unavailable = FakeProvider("searxng", available=False)
    router = _router(searxng_unavailable)
    with pytest.raises(NoProvidersAvailableError):
        router.resolve(Provider.SEARXNG, Vertical.WEB)


# ─────────────────────────────────────── utility methods ─────────────────────

def test_all_providers_returns_all():
    a = FakeProvider("a")
    b = FakeProvider("b", available=False)
    router = _router(a, b)
    assert len(router.all_providers()) == 2


def test_enabled_providers_filters_unavailable():
    a = FakeProvider("a")
    b = FakeProvider("b", available=False)
    router = _router(a, b)
    enabled = router.enabled_providers()
    assert len(enabled) == 1
    assert enabled[0].provider_id == "a"


def test_get_by_id_returns_correct_provider():
    a = FakeProvider("a")
    b = FakeProvider("b")
    router = _router(a, b)
    assert router.get_by_id("a") is a
    assert router.get_by_id("missing") is None


# ─────────────────────────────────────── resolve_with_fallback ───────────────

def test_resolve_with_fallback_auto_returns_ordered_candidates():
    searxng = FakeProvider("searxng")
    ddgs = FakeProvider("ddgs")
    router = _router(ddgs, searxng)   # registration order shouldn't affect preference
    candidates = router.resolve_with_fallback(Provider.AUTO, Vertical.WEB)
    # searxng before ddgs per _AUTO_PREFERENCE_WEB
    assert candidates[0].provider_id == "searxng"
    assert candidates[1].provider_id == "ddgs"


def test_resolve_with_fallback_auto_skips_unavailable():
    searxng = FakeProvider("searxng", available=False)
    ddgs = FakeProvider("ddgs")
    router = _router(searxng, ddgs)
    candidates = router.resolve_with_fallback(Provider.AUTO, Vertical.WEB)
    assert len(candidates) == 1
    assert candidates[0].provider_id == "ddgs"


def test_resolve_with_fallback_auto_includes_out_of_preference_providers():
    searxng = FakeProvider("searxng")
    custom = FakeProvider("custom_provider")  # not in preference list → appended last
    router = _router(custom, searxng)
    candidates = router.resolve_with_fallback(Provider.AUTO, Vertical.WEB)
    pids = [c.provider_id for c in candidates]
    assert pids[0] == "searxng"
    assert "custom_provider" in pids


def test_resolve_with_fallback_auto_raises_when_no_candidates():
    router = _router(FakeProvider("searxng", available=False))
    with pytest.raises(NoProvidersAvailableError):
        router.resolve_with_fallback(Provider.AUTO, Vertical.WEB)


def test_resolve_with_fallback_explicit_returns_single_no_fallback():
    searxng = FakeProvider("searxng")
    ddgs = FakeProvider("ddgs")
    router = _router(searxng, ddgs)
    # Explicit selection: only that provider returned, no others for fallback
    candidates = router.resolve_with_fallback(Provider.SEARXNG, Vertical.WEB)
    assert len(candidates) == 1
    assert candidates[0].provider_id == "searxng"


def test_resolve_with_fallback_explicit_raises_not_found():
    router = _router(FakeProvider("ddgs"))
    with pytest.raises(ProviderNotFoundError):
        router.resolve_with_fallback(Provider.SEARXNG, Vertical.WEB)


def test_resolve_with_fallback_news_vertical_order():
    searxng = FakeProvider("searxng", verticals=[Vertical.WEB, Vertical.NEWS])
    ddgs = FakeProvider("ddgs", verticals=[Vertical.WEB, Vertical.NEWS])
    router = _router(ddgs, searxng)
    candidates = router.resolve_with_fallback(Provider.AUTO, Vertical.NEWS)
    assert candidates[0].provider_id == "searxng"
    assert candidates[1].provider_id == "ddgs"


def test_resolve_with_fallback_images_vertical_includes_ddgs():
    searxng = FakeProvider("searxng", verticals=[Vertical.IMAGES])
    ddgs = FakeProvider("ddgs", verticals=[Vertical.IMAGES])
    router = _router(ddgs, searxng)
    candidates = router.resolve_with_fallback(Provider.AUTO, Vertical.IMAGES)
    pids = [c.provider_id for c in candidates]
    assert "searxng" in pids
    assert "ddgs" in pids
    assert pids.index("searxng") < pids.index("ddgs")


def test_resolve_returns_only_first_candidate_of_fallback_list():
    searxng = FakeProvider("searxng")
    ddgs = FakeProvider("ddgs")
    router = _router(ddgs, searxng)
    # resolve() still returns only the first candidate for backward compat
    result = router.resolve(Provider.AUTO, Vertical.WEB)
    assert len(result) == 1
    assert result[0].provider_id == "searxng"


def test_resolve_with_fallback_skips_vertical_mismatch():
    # ddgs only supports WEB; images should not include it
    ddgs = FakeProvider("ddgs", verticals=[Vertical.WEB])
    router = _router(ddgs)
    with pytest.raises(NoProvidersAvailableError):
        router.resolve_with_fallback(Provider.AUTO, Vertical.IMAGES)
