# ---------------------------------------------------------------------------
# tests/unit/test_provider_protocol.py
# Verify that every concrete provider satisfies the BaseSearchProvider contract.
# ---------------------------------------------------------------------------
from __future__ import annotations

import inspect

import pytest

from app.providers.base import BaseSearchProvider
from app.providers.ddg import DuckDuckGoProvider
from app.providers.brave import BraveSearchProvider
from app.providers.serper import SerperProvider
from app.providers.searxng import SearXNGProvider


# ─────────────────────────────────────── helpers ─────────────────────────────

def _make_ddg() -> DuckDuckGoProvider:
    import httpx
    return DuckDuckGoProvider(client=httpx.AsyncClient(), base_url="https://html.duckduckgo.com/html/")


def _make_brave() -> BraveSearchProvider:
    import httpx
    return BraveSearchProvider(client=httpx.AsyncClient(), api_key="", base_url="https://api.search.brave.com/res/v1/web/search")


def _make_serper() -> SerperProvider:
    import httpx
    return SerperProvider(client=httpx.AsyncClient(), api_key="", base_url="https://google.serper.dev/search")


def _make_searxng() -> SearXNGProvider:
    import httpx
    return SearXNGProvider(client=httpx.AsyncClient(), base_url="http://localhost:8080")


ALL_PROVIDERS = [_make_ddg, _make_brave, _make_serper, _make_searxng]
ALL_IDS = ["ddg", "brave", "serper", "searxng"]


# ─────────────────────────────────────── protocol conformance ────────────────

@pytest.mark.parametrize("factory,expected_id", zip(ALL_PROVIDERS, ALL_IDS))
def test_provider_id_matches_expected(factory, expected_id):
    assert factory().provider_id == expected_id


@pytest.mark.parametrize("factory", ALL_PROVIDERS)
def test_display_name_is_non_empty_string(factory):
    assert isinstance(factory().display_name, str)
    assert factory().display_name.strip()


@pytest.mark.parametrize("factory", ALL_PROVIDERS)
def test_description_is_non_empty_string(factory):
    assert isinstance(factory().description, str)
    assert factory().description.strip()


@pytest.mark.parametrize("factory", ALL_PROVIDERS)
def test_is_available_returns_bool(factory):
    result = factory().is_available()
    assert isinstance(result, bool)


@pytest.mark.parametrize("factory", ALL_PROVIDERS)
def test_get_capabilities_returns_list(factory):
    caps = factory().get_capabilities()
    assert isinstance(caps, list)
    assert len(caps) >= 1, "Provider must declare at least one capability"


@pytest.mark.parametrize("factory", ALL_PROVIDERS)
def test_health_is_coroutine(factory):
    p = factory()
    assert inspect.iscoroutinefunction(p.health)


@pytest.mark.parametrize("factory", ALL_PROVIDERS)
def test_search_web_is_coroutine(factory):
    p = factory()
    assert inspect.iscoroutinefunction(p.search_web)


@pytest.mark.parametrize("factory", ALL_PROVIDERS)
def test_get_info_returns_provider_info(factory):
    from app.models.provider import ProviderInfo
    info = factory().get_info()
    assert isinstance(info, ProviderInfo)
    assert info.id == factory().provider_id


@pytest.mark.parametrize("factory", ALL_PROVIDERS)
def test_get_info_capabilities_matches_get_capabilities(factory):
    p = factory()
    info = p.get_info()
    caps = p.get_capabilities()
    assert set(info.capabilities) == {c.vertical.value for c in caps}


@pytest.mark.parametrize("factory", ALL_PROVIDERS)
def test_legacy_search_shim_is_coroutine(factory):
    """The legacy search() shim must still be a coroutine function."""
    p = factory()
    assert inspect.iscoroutinefunction(p.search)


# ─────────────────────────────────────── DDG specifics ───────────────────────

def test_ddg_does_not_require_api_key():
    assert DuckDuckGoProvider(
        client=__import__("httpx").AsyncClient(), base_url=""
    ).requires_api_key is False


def test_ddg_is_always_available():
    assert _make_ddg().is_available() is True


# ─────────────────────────────────────── credential-gated providers ──────────

def test_brave_unavailable_without_key():
    assert _make_brave().is_available() is False


def test_serper_unavailable_without_key():
    assert _make_serper().is_available() is False


def test_searxng_unavailable_without_base_url():
    import httpx
    p = SearXNGProvider(client=httpx.AsyncClient(), base_url="")
    assert p.is_available() is False


def test_searxng_available_with_base_url():
    assert _make_searxng().is_available() is True
