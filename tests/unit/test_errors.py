# ---------------------------------------------------------------------------
# tests/unit/test_errors.py
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest

from app.core.errors import (
    AllProvidersFailed,
    ErrorCode,
    NoProvidersAvailableError,
    ProviderAuthError,
    ValidationError,
    WebSearchServiceError,
)


def test_base_error_defaults():
    e = WebSearchServiceError("oops")
    assert e.message == "oops"
    assert e.code == ErrorCode.INTERNAL_ERROR
    assert e.status_code == 500


def test_validation_error_status():
    e = ValidationError("bad input")
    assert e.status_code == 422
    assert e.code == ErrorCode.VALIDATION_ERROR


def test_no_providers_error():
    e = NoProvidersAvailableError("no providers")
    assert e.status_code == 503


def test_all_providers_failed():
    e = AllProvidersFailed("all down")
    assert e.status_code == 502


def test_provider_auth_error():
    e = ProviderAuthError("bad key")
    assert e.status_code == 401


def test_to_detail():
    e = WebSearchServiceError("test", code=ErrorCode.TIMEOUT, field="query")
    detail = e.to_detail()
    assert detail.code == ErrorCode.TIMEOUT
    assert detail.field == "query"
    assert detail.message == "test"
