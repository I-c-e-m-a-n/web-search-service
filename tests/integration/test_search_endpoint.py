# ---------------------------------------------------------------------------
# tests/integration/test_search_endpoint.py
# ---------------------------------------------------------------------------
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.search import reset_search_service
from app.main import app
from app.models.search import InternalSearchResult, ProviderBucket
from app.services.cache import reset_cache_service
from app.services.resilience import reset_resilience


def _mock_result(provider_id: str = "ddg", n: int = 3) -> ProviderBucket:
    items = [
        InternalSearchResult(
            title=f"Result {i}",
            url=f"https://example.com/{provider_id}/{i}",
            snippet=f"Snippet {i}",
            provider_rank=i,
        )
        for i in range(1, n + 1)
    ]
    return ProviderBucket(provider_id=provider_id, items=items, elapsed_ms=50.0)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def reset_global_state():
    """Reset all global state before each test."""
    reset_search_service()
    reset_cache_service()
    reset_resilience()
    yield


def test_search_missing_query_returns_422(client):
    resp = client.post("/v1/search", json={})
    assert resp.status_code == 422


def test_search_empty_query_returns_422(client):
    resp = client.post("/v1/search", json={"query": "   "})
    assert resp.status_code == 422


def test_search_with_mocked_ddg(client):
    mock_result = _mock_result()
    with patch(
        "app.providers.ddg.DuckDuckGoProvider.search_web",
        new_callable=AsyncMock,
        return_value=mock_result,
    ):
        resp = client.post("/v1/search", json={"query": "python programming"})

    assert resp.status_code == 200
    data = resp.json()
    assert "meta" in data
    assert "data" in data
    assert isinstance(data["data"], list)


def test_search_envelope_schema(client):
    mock_result = _mock_result()
    with patch(
        "app.providers.ddg.DuckDuckGoProvider.search_web",
        new_callable=AsyncMock,
        return_value=mock_result,
    ):
        resp = client.post("/v1/search", json={"query": "test"})

    body = resp.json()
    assert "request_id" in body
    assert "provider_used" in body
    assert "took_ms" in body
    assert "meta" in body
    assert "data" in body
    assert "errors" in body
    meta = body["meta"]
    assert "query" in meta
    assert "providers_queried" in meta
    assert "providers_succeeded" in meta
    assert "total_results" in meta


def test_normalized_result_schema(client):
    mock_result = _mock_result()
    with patch(
        "app.providers.ddg.DuckDuckGoProvider.search_web",
        new_callable=AsyncMock,
        return_value=mock_result,
    ):
        resp = client.post("/v1/search", json={"query": "test"})

    items = resp.json()["data"]
    if items:
        item = items[0]
        assert "title" in item
        assert "url" in item
        assert "rank" in item
        assert "score" in item
        assert "display_url" in item
        assert "snippet" in item
        assert "provider_rank" in item


def test_search_max_results_respected(client):
    mock_result = _mock_result(n=10)
    with patch(
        "app.providers.ddg.DuckDuckGoProvider.search_web",
        new_callable=AsyncMock,
        return_value=mock_result,
    ):
        resp = client.post("/v1/search", json={"query": "test", "max_results": 3})

    assert len(resp.json()["data"]) <= 3


def test_search_invalid_max_results(client):
    resp = client.post("/v1/search", json={"query": "test", "max_results": 0})
    assert resp.status_code == 422


def test_search_error_envelope_on_no_providers(client):
    """When all providers fail, service returns structured error."""
    mock_result = ProviderBucket(provider_id="ddg", error="connection refused", elapsed_ms=0)
    with patch(
        "app.providers.ddg.DuckDuckGoProvider.search_web",
        new_callable=AsyncMock,
        return_value=mock_result,
    ):
        resp = client.post("/v1/search", json={"query": "test"})

    assert resp.status_code in (502, 503)
    data = resp.json()
    assert "errors" in data
    assert "request_id" in data
