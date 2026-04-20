# ---------------------------------------------------------------------------
# tests/integration/test_health_endpoint.py
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_health_returns_200(client):
    resp = client.get("/v1/health")
    assert resp.status_code == 200


def test_health_response_schema(client):
    data = client.get("/v1/health").json()
    assert "status" in data
    assert "version" in data
    assert "uptime_seconds" in data
    assert "components" in data
    assert isinstance(data["components"], list)


def test_health_has_request_id_header(client):
    resp = client.get("/v1/health")
    assert "x-request-id" in resp.headers


def test_health_echoes_request_id(client):
    resp = client.get("/v1/health", headers={"X-Request-ID": "test-abc"})
    assert resp.headers["x-request-id"] == "test-abc"


def test_health_response_time_header(client):
    resp = client.get("/v1/health")
    assert "x-response-time-ms" in resp.headers
