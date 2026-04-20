# ---------------------------------------------------------------------------
# tests/integration/test_fetch_endpoint.py — POST /v1/fetch integration tests
#
# All network I/O is mocked at the fetcher level via patch.
# Tests cover:
#   - Successful fetch + extraction (main_text, metadata_only, raw_html)
#   - Envelope schema validation
#   - Non-HTML content-type rejection (415)
#   - Oversize response rejection (413)
#   - Timeout (504)
#   - Network error (502)
#   - Unsupported scheme (422 from model validator)
#   - include_html flag
#   - include_metadata=False skips metadata
#   - timeout_ms per-request override
#   - extractor_used field in response
#   - extractor fallback (trafilatura → readability)
# ---------------------------------------------------------------------------
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.search import reset_search_service
from app.services.extractor import ExtractionResult
from app.services.cache import reset_cache_service
from app.services.resilience import reset_resilience
from app.services.fetcher import (
    FetchContentTypeError,
    FetchNetworkError,
    FetchRedirectError,
    FetchSchemeError,
    FetchSecurityError,
    FetchSizeError,
    FetchTimeoutError,
    FetchedPage,
)

# ─────────────────────────────────────── fixtures ────────────────────────────

_ARTICLE_HTML = """
<html>
<head>
  <title>Test Article</title>
  <meta property="og:title" content="OG Test Article" />
  <meta name="description" content="Article description" />
  <meta name="author" content="Alice" />
</head>
<body>
  <article>
    <h1>Test Article</h1>
    <p>First paragraph of article text for testing extraction pipeline.</p>
    <p>Second paragraph with more content to ensure trafilatura word threshold is met
    and the extraction result is not considered too sparse to be useful.</p>
    <p>Third paragraph with even more text to solidly pass the quality threshold check
    and produce a meaningful word count in the final extraction result output.</p>
  </article>
</body>
</html>
"""

_GOOD_PAGE = FetchedPage(
    url="https://example.com/article",
    requested_url="https://example.com/article",
    status_code=200,
    content_type="text/html; charset=utf-8",
    html=_ARTICLE_HTML,
    response_bytes=len(_ARTICLE_HTML.encode()),
    elapsed_ms=120.0,
)

_GOOD_EXTRACTION = ExtractionResult(
    extractor_used="trafilatura",
    text="First paragraph of article text. Second paragraph with more content.",
    word_count=12,
    title="Test Article",
    byline="Alice",
    site_name="example.com",
    published_at="2024-01-15",
    language="en",
)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def reset_cache():
    """Reset all global state before each test to prevent interference."""
    reset_search_service()
    reset_cache_service()
    reset_resilience()
    yield


def _mock_fetch(page: FetchedPage = _GOOD_PAGE):
    return patch("app.api.fetch.fetch_url", new=AsyncMock(return_value=page))


def _mock_extract(result: ExtractionResult = _GOOD_EXTRACTION):
    return patch("app.api.fetch.extract_content", return_value=result)


# ─────────────────────────────────────── validation ──────────────────────────

class TestFetchValidation:
    def test_missing_url_returns_422(self, client):
        resp = client.post("/v1/fetch", json={})
        assert resp.status_code == 422

    def test_blank_url_returns_422(self, client):
        resp = client.post("/v1/fetch", json={"url": "  "})
        assert resp.status_code == 422

    def test_non_http_scheme_returns_422(self, client):
        resp = client.post("/v1/fetch", json={"url": "ftp://example.com/file"})
        assert resp.status_code == 422

    def test_javascript_scheme_returns_422(self, client):
        resp = client.post("/v1/fetch", json={"url": "javascript:alert(1)"})
        assert resp.status_code == 422

    def test_timeout_ms_over_limit_returns_422(self, client):
        resp = client.post("/v1/fetch", json={"url": "https://x.com", "timeout_ms": 99999})
        assert resp.status_code == 422

    def test_timeout_ms_zero_is_valid(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com", "timeout_ms": 0})
        assert resp.status_code == 200


# ─────────────────────────────────────── success paths ───────────────────────

class TestFetchSuccess:
    def test_main_text_returns_200(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com/article"})
        assert resp.status_code == 200

    def test_envelope_schema_present(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        body = resp.json()
        for key in ("request_id", "provider_used", "took_ms", "meta", "data", "errors"):
            assert key in body, f"missing key: {key}"

    def test_data_fields_present(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        data = resp.json()["data"]
        for field in ("url", "requested_url", "status_code", "content_type",
                      "extract_mode", "extractor_used", "title", "byline",
                      "site_name", "published_at", "language", "text", "word_count", "html"):
            assert field in data, f"missing field: {field}"

    def test_extractor_used_populated(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        assert resp.json()["data"]["extractor_used"] == "trafilatura"

    def test_word_count_matches_extraction(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        assert resp.json()["data"]["word_count"] == _GOOD_EXTRACTION.word_count

    def test_byline_populated(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        assert resp.json()["data"]["byline"] == "Alice"

    def test_site_name_populated(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        assert resp.json()["data"]["site_name"] == "example.com"

    def test_published_at_populated(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        assert resp.json()["data"]["published_at"] == "2024-01-15"

    def test_meta_vertical_and_extract_mode(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        meta = resp.json()["meta"]
        assert meta["extract_mode"] == "main_text"
        assert meta["final_url"] == "https://example.com/article"

    def test_metadata_only_mode(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={
                "url": "https://example.com",
                "extract_mode": "metadata_only",
            })
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["extract_mode"] == "metadata_only"

    def test_raw_html_mode_returns_html(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={
                "url": "https://example.com",
                "extract_mode": "raw_html",
            })
        data = resp.json()["data"]
        assert data["extract_mode"] == "raw_html"
        assert data["html"] == _ARTICLE_HTML

    def test_include_html_true_populates_html_in_main_text_mode(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={
                "url": "https://example.com",
                "extract_mode": "main_text",
                "include_html": True,
            })
        assert resp.json()["data"]["html"] == _ARTICLE_HTML

    def test_include_html_false_no_html_in_main_text_mode(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={
                "url": "https://example.com",
                "extract_mode": "main_text",
                "include_html": False,
            })
        assert resp.json()["data"]["html"] == ""

    def test_include_metadata_true_populates_metadata(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={
                "url": "https://example.com",
                "include_metadata": True,
            })
        meta = resp.json()["data"]["metadata"]
        assert isinstance(meta, dict)
        # OG title from _ARTICLE_HTML
        assert meta.get("title") == "OG Test Article"

    def test_include_metadata_false_gives_empty_metadata(self, client):
        with _mock_fetch(), _mock_extract():
            resp = client.post("/v1/fetch", json={
                "url": "https://example.com",
                "include_metadata": False,
            })
        meta = resp.json()["data"]["metadata"]
        assert meta.get("title", "") == ""

    def test_timeout_ms_respected(self, client):
        captured = {}

        async def _capture_fetch(url, *, client, timeout_s, max_bytes, max_redirects):
            captured["timeout_s"] = timeout_s
            captured["max_redirects"] = max_redirects
            return _GOOD_PAGE

        with patch("app.api.fetch.fetch_url", new=_capture_fetch), _mock_extract():
            client.post("/v1/fetch", json={"url": "https://example.com", "timeout_ms": 3000})

        assert abs(captured["timeout_s"] - 3.0) < 0.01

    def test_final_url_reflects_redirect(self, client):
        redirected = FetchedPage(
            url="https://example.com/final",
            requested_url="https://example.com/redirect",
            status_code=200,
            content_type="text/html",
            html=_ARTICLE_HTML,
            response_bytes=100,
            elapsed_ms=50.0,
        )
        with _mock_fetch(redirected), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://example.com/redirect"})
        data = resp.json()["data"]
        assert data["url"] == "https://example.com/final"
        assert data["requested_url"] == "https://example.com/redirect"


# ─────────────────────────────────────── error paths ─────────────────────────

class TestFetchErrors:
    def test_non_html_content_type_returns_415(self, client):
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchContentTypeError("Content-Type 'application/pdf' is not HTML")
        )):
            resp = client.post("/v1/fetch", json={"url": "https://example.com/doc.pdf"})
        assert resp.status_code == 415

    def test_oversize_response_returns_413(self, client):
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchSizeError("Response exceeds 5242880 bytes")
        )):
            resp = client.post("/v1/fetch", json={"url": "https://example.com/huge"})
        assert resp.status_code == 413

    def test_timeout_returns_504(self, client):
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchTimeoutError("Timeout fetching https://slow.com")
        )):
            resp = client.post("/v1/fetch", json={"url": "https://slow.com"})
        assert resp.status_code == 504

    def test_network_error_returns_502(self, client):
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchNetworkError("Connection refused")
        )):
            resp = client.post("/v1/fetch", json={"url": "https://down.example.com"})
        assert resp.status_code == 502

    def test_error_envelope_has_errors_list(self, client):
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchTimeoutError("Timeout")
        )):
            resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        body = resp.json()
        assert "errors" in body
        assert len(body["errors"]) > 0
        assert "message" in body["errors"][0]

    def test_error_envelope_has_request_id(self, client):
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchNetworkError("fail")
        )):
            resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        assert "request_id" in resp.json()


# ─────────────────────────────────────── extractor fallback ──────────────────

class TestExtractorFallback:
    def test_readability_used_when_trafilatura_fails(self, client):
        readability_result = ExtractionResult(
            extractor_used="readability",
            text="Article text from readability fallback with enough words here.",
            word_count=11,
            title="Fallback Title",
        )
        with _mock_fetch():
            with patch("app.api.fetch.extract_content", return_value=readability_result):
                resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        assert resp.json()["data"]["extractor_used"] == "readability"

    def test_extractor_none_when_both_fail(self, client):
        no_result = ExtractionResult(extractor_used="none", text="", word_count=0)
        with _mock_fetch():
            with patch("app.api.fetch.extract_content", return_value=no_result):
                resp = client.post("/v1/fetch", json={"url": "https://example.com"})
        data = resp.json()["data"]
        assert data["extractor_used"] == "none"
        assert data["text"] == ""
        assert data["word_count"] == 0
        assert resp.status_code == 200  # not an error — extraction is best-effort

    def test_title_falls_back_to_metadata_title_when_extractor_gives_none(self, client):
        no_title_result = ExtractionResult(
            extractor_used="trafilatura",
            text="Some extracted text here for testing title fallback.",
            word_count=9,
            title="",  # extractor produced no title
        )
        with _mock_fetch(), patch("app.api.fetch.extract_content", return_value=no_title_result):
            resp = client.post("/v1/fetch", json={"url": "https://example.com", "include_metadata": True})
        # title should fall back to metadata.title from OG tag
        assert resp.json()["data"]["title"] == "OG Test Article"


# ─────────────────────────────────────── security blocking ─────────────────────

class TestFetchSecurity:
    def test_file_scheme_blocked_at_validator_returns_422(self, client):
        """file:// URLs are blocked by FetchRequest model validator before reaching fetcher."""
        resp = client.post("/v1/fetch", json={"url": "file:///etc/passwd"})
        assert resp.status_code == 422
        assert "http" in resp.json()["errors"][0]["message"].lower()

    def test_ftp_scheme_blocked_at_validator_returns_422(self, client):
        """ftp:// URLs are blocked by FetchRequest model validator before reaching fetcher."""
        resp = client.post("/v1/fetch", json={"url": "ftp://ftp.example.com/file.txt"})
        assert resp.status_code == 422

    def test_localhost_blocked_returns_403(self, client):
        """127.0.0.1 should be blocked by IP validation."""
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchSecurityError("IP address 127.0.0.1 is blocked for security reasons.")
        )):
            resp = client.post("/v1/fetch", json={"url": "http://127.0.0.1/secret"})
        assert resp.status_code == 403
        assert "127.0.0.1" in resp.json()["errors"][0]["message"]

    def test_private_ip_blocked_returns_403(self, client):
        """192.168.x.x should be blocked by IP validation."""
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchSecurityError("IP address 192.168.1.1 is blocked for security reasons.")
        )):
            resp = client.post("/v1/fetch", json={"url": "http://192.168.1.1/admin"})
        assert resp.status_code == 403
        assert "192.168.1.1" in resp.json()["errors"][0]["message"]

    def test_cloud_metadata_blocked_returns_403(self, client):
        """169.254.169.254 (AWS/GCP/Azure metadata) should be blocked."""
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchSecurityError("IP address 169.254.169.254 is blocked for security reasons.")
        )):
            resp = client.post("/v1/fetch", json={"url": "http://169.254.169.254/latest/meta-data/"})
        assert resp.status_code == 403
        assert "169.254.169.254" in resp.json()["errors"][0]["message"]

    def test_link_local_blocked_returns_403(self, client):
        """169.254.x.x link-local should be blocked."""
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchSecurityError("IP address 169.254.1.1 is blocked for security reasons.")
        )):
            resp = client.post("/v1/fetch", json={"url": "http://169.254.1.1/service"})
        assert resp.status_code == 403

    def test_dns_resolved_private_ip_blocked_returns_403(self, client):
        """If DNS resolves to a private IP, the request should be blocked."""
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchSecurityError("Resolved IP 192.168.1.1 for internal.example.com is blocked for security reasons.")
        )):
            resp = client.post("/v1/fetch", json={"url": "http://internal.example.com/"})
        assert resp.status_code == 403
        assert "192.168.1.1" in resp.json()["errors"][0]["message"]

    def test_redirect_limit_exceeded_returns_400(self, client):
        """Too many redirects should return 400."""
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchRedirectError("Redirect limit exceeded: 5 redirects (max: 5)")
        )):
            resp = client.post("/v1/fetch", json={"url": "http://redirect-loop.example.com/"})
        assert resp.status_code == 400
        assert "redirect" in resp.json()["errors"][0]["message"].lower()

    def test_redirect_to_private_ip_blocked_returns_400(self, client):
        """Redirect to private IP should be blocked."""
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchRedirectError("Redirect to blocked URL: IP address 192.168.1.1 is blocked for security reasons.")
        )):
            resp = client.post("/v1/fetch", json={"url": "http://redirect-evil.example.com/"})
        assert resp.status_code == 400
        assert "redirect" in resp.json()["errors"][0]["message"].lower()

    def test_security_error_has_proper_error_code(self, client):
        """Security errors should have VALIDATION_ERROR code."""
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchSecurityError("IP address 127.0.0.1 is blocked.")
        )):
            resp = client.post("/v1/fetch", json={"url": "http://127.0.0.1/"})
        body = resp.json()
        assert body["errors"][0]["code"] == "VALIDATION_ERROR"

    def test_redirect_error_has_proper_error_code(self, client):
        """Redirect errors should have VALIDATION_ERROR code."""
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchRedirectError("Redirect limit exceeded.")
        )):
            resp = client.post("/v1/fetch", json={"url": "http://example.com/"})
        body = resp.json()
        assert body["errors"][0]["code"] == "VALIDATION_ERROR"

    def test_security_error_envelope_has_request_id(self, client):
        """Security error responses should include request_id."""
        with patch("app.api.fetch.fetch_url", new=AsyncMock(
            side_effect=FetchSecurityError("IP address 127.0.0.1 is blocked.")
        )):
            resp = client.post("/v1/fetch", json={"url": "http://127.0.0.1/"})
        assert "request_id" in resp.json()


# ─────────────────────────────────────── redirect handling ─────────────────────

class TestFetchRedirectHandling:
    def test_max_redirects_config_passed_to_fetcher(self, client):
        """Verify that max_redirects from config is passed to fetch_url."""
        captured = {}

        async def _capture_fetch(url, *, client, timeout_s, max_bytes, max_redirects):
            captured["max_redirects"] = max_redirects
            return _GOOD_PAGE

        with patch("app.api.fetch.fetch_url", new=_capture_fetch), _mock_extract():
            client.post("/v1/fetch", json={"url": "https://example.com"})

        assert captured["max_redirects"] == 5  # Default config value

    def test_successful_fetch_with_redirects_returns_200(self, client):
        """A successful fetch with some redirects should return 200."""
        redirected_page = FetchedPage(
            url="https://final.example.com/page",
            requested_url="https://start.example.com/page",
            status_code=200,
            content_type="text/html",
            html=_ARTICLE_HTML,
            response_bytes=1000,
            elapsed_ms=150.0,
        )
        with _mock_fetch(redirected_page), _mock_extract():
            resp = client.post("/v1/fetch", json={"url": "https://start.example.com/page"})
        assert resp.status_code == 200
        assert resp.json()["data"]["url"] == "https://final.example.com/page"
