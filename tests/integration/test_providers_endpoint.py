# ---------------------------------------------------------------------------
# tests/integration/test_providers_endpoint.py
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_providers_returns_200(client):
    resp = client.get("/v1/providers")
    assert resp.status_code == 200


def test_providers_schema(client):
    data = client.get("/v1/providers").json()
    assert "providers" in data
    assert "total" in data
    assert "enabled_count" in data
    assert isinstance(data["providers"], list)


def test_providers_ddg_present_by_default(client):
    data = client.get("/v1/providers").json()
    ids = [p["id"] for p in data["providers"]]
    assert "ddg" in ids


def test_provider_item_schema(client):
    data = client.get("/v1/providers").json()
    p = next(p for p in data["providers"] if p["id"] == "ddg")
    assert "name" in p
    assert "status" in p
    assert "requires_api_key" in p
    assert "capabilities" in p


def test_providers_counts_consistent(client):
    data = client.get("/v1/providers").json()
    assert data["total"] == len(data["providers"])
    enabled = sum(1 for p in data["providers"] if p["status"] == "enabled")
    assert data["enabled_count"] == enabled
