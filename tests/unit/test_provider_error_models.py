# ---------------------------------------------------------------------------
# tests/unit/test_provider_error_models.py
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest

from app.models.provider import (
    ProviderCapability,
    ProviderError,
    ProviderErrorCode,
    ProviderHealth,
    ProviderHealthStatus,
)
from app.models.enums import SafeSearch, TimeRange, Vertical
from app.providers.base import make_provider_error, _unsupported_bucket


# ─────────────────────────────────────── ProviderError ───────────────────────

def test_provider_error_fields():
    err = ProviderError(
        provider_id="ddg",
        code=ProviderErrorCode.TIMEOUT,
        message="Request timed out",
        retryable=True,
        http_status=None,
    )
    assert err.provider_id == "ddg"
    assert err.code == ProviderErrorCode.TIMEOUT
    assert err.retryable is True
    assert err.http_status is None


def test_make_provider_error_factory():
    err = make_provider_error(
        "brave",
        ProviderErrorCode.AUTH_FAILED,
        "Invalid API key",
        retryable=False,
        http_status=401,
    )
    assert err.provider_id == "brave"
    assert err.code == ProviderErrorCode.AUTH_FAILED
    assert err.http_status == 401
    assert err.retryable is False


def test_provider_error_code_values_are_strings():
    for code in ProviderErrorCode:
        assert isinstance(code.value, str)


def test_unsupported_bucket_has_error():
    bucket = _unsupported_bucket("ddg", "search_images")
    assert bucket.error is not None
    assert "ddg" in bucket.error
    assert bucket.provider_error is not None
    assert bucket.provider_error.code == ProviderErrorCode.UNSUPPORTED_VERTICAL


def test_unsupported_bucket_not_retryable():
    bucket = _unsupported_bucket("ddg", "search_news")
    assert bucket.provider_error.retryable is False


# ─────────────────────────────────────── ProviderHealth ──────────────────────

def test_provider_health_ok():
    h = ProviderHealth(
        provider_id="ddg",
        status=ProviderHealthStatus.OK,
        available=True,
        latency_ms=42.0,
    )
    assert h.available is True
    assert h.last_error is None


def test_provider_health_down_with_error():
    h = ProviderHealth(
        provider_id="brave",
        status=ProviderHealthStatus.DOWN,
        available=False,
        last_error="Connection refused",
    )
    assert h.available is False
    assert "refused" in h.last_error


# ─────────────────────────────────────── ProviderCapability ──────────────────

def test_provider_capability_defaults():
    cap = ProviderCapability(vertical=Vertical.WEB)
    assert cap.supports_safe_search is False
    assert cap.supports_time_range is False
    assert cap.supported_safe_search_values == []
    assert cap.max_results == 100


def test_provider_capability_full():
    cap = ProviderCapability(
        vertical=Vertical.NEWS,
        supports_safe_search=True,
        supports_time_range=True,
        supported_safe_search_values=list(SafeSearch),
        supported_time_range_values=list(TimeRange),
        max_results=50,
        notes="News vertical via SearXNG",
    )
    assert cap.vertical == Vertical.NEWS
    assert SafeSearch.STRICT in cap.supported_safe_search_values
    assert TimeRange.WEEK in cap.supported_time_range_values
    assert cap.notes == "News vertical via SearXNG"
