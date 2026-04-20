# ---------------------------------------------------------------------------
# tests/contract/test_openapi_contract.py — verify the OpenAPI schema is stable
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app

REQUIRED_PATHS = [
    "/v1/health",
    "/v1/capabilities",
    "/v1/providers",
    "/v1/search",
    "/v1/news",
    "/v1/images",
    "/v1/fetch",
]

REQUIRED_SCHEMAS = [
    "HealthResponse",
    "CapabilitiesResponse",
    "ProvidersResponse",
    "SearchRequest",
    "NormalizedResult",
    "NewsSearchRequest",
    "ImageSearchRequest",
    "ImageResult",
    "FetchRequest",
    "FetchResult",
    "ErrorEnvelope",
]


@pytest.fixture(scope="module")
def openapi(tmp_path_factory):
    with TestClient(app) as client:
        resp = client.get("/openapi.json")
        assert resp.status_code == 200
        return resp.json()


def test_openapi_version(openapi):
    assert openapi["openapi"].startswith("3.")


def test_required_paths_present(openapi):
    for path in REQUIRED_PATHS:
        assert path in openapi["paths"], f"Missing path: {path}"


def test_required_schemas_present(openapi):
    schemas = openapi.get("components", {}).get("schemas", {})
    for name in REQUIRED_SCHEMAS:
        assert name in schemas, f"Missing schema: {name}"


def test_health_get_operation(openapi):
    op = openapi["paths"]["/v1/health"]["get"]
    assert "summary" in op
    assert "200" in op["responses"]


def test_search_post_operation(openapi):
    op = openapi["paths"]["/v1/search"]["post"]
    assert "requestBody" in op
    assert "200" in op["responses"]


def test_all_paths_have_tags(openapi):
    for path, methods in openapi["paths"].items():
        for method, op in methods.items():
            assert "tags" in op, f"Missing tags on {method.upper()} {path}"


def test_error_envelope_schema_fields(openapi):
    schema = openapi["components"]["schemas"]["ErrorEnvelope"]
    props = schema.get("properties", {})
    assert "request_id" in props
    assert "status" in props
    assert "errors" in props
