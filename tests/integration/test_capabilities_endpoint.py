# ---------------------------------------------------------------------------
# tests/integration/test_capabilities_endpoint.py
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_capabilities_returns_200(client):
    resp = client.get("/v1/capabilities")
    assert resp.status_code == 200


def test_capabilities_schema(client):
    data = client.get("/v1/capabilities").json()
    assert "service" in data
    assert "version" in data
    assert "capabilities" in data
    assert isinstance(data["capabilities"], list)
    assert len(data["capabilities"]) > 0


def test_capabilities_includes_web_search(client):
    data = client.get("/v1/capabilities").json()
    names = [c["name"] for c in data["capabilities"]]
    assert "web_search" in names


def test_capabilities_has_request_id(client):
    resp = client.get("/v1/capabilities")
    assert "x-request-id" in resp.headers
