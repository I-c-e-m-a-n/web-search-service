# ---------------------------------------------------------------------------
# tests/unit/test_searxng_provider.py
#
# Unit tests for providers/searxng.py covering:
#   - build_query_params — canonical → SearXNG param mapping
#   - _parse_results     — SearXNG JSON → InternalSearchResult normalisation
#   - _parse_date        — ISO 8601 date parsing
#   - _extract_raw       — raw field isolation
#   - SearXNGProvider    — mocked HTTP: success and all failure paths
# ---------------------------------------------------------------------------
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.models.enums import SafeSearch, TimeRange, Vertical
from app.models.provider import ProviderErrorCode, ProviderHealthStatus
from app.models.search import SearchRequest
from app.models.news import NewsSearchRequest
from app.models.images import ImageSearchRequest
from app.providers.searxng import (
    SearXNGProvider,
    _extract_raw,
    _parse_date,
    _parse_results,
    build_query_params,
    _CATEGORY_GENERAL,
    _CATEGORY_NEWS,
    _CATEGORY_IMAGES,
)


# ─────────────────────────────────────── helpers ─────────────────────────────

def _provider(base_url: str = "http://searxng.local", timeout_s: float = 10.0) -> SearXNGProvider:
    return SearXNGProvider(
        client=httpx.AsyncClient(),
        base_url=base_url,
        api_key="",
        timeout_s=timeout_s,
    )


def _mock_response(body: dict, status: int = 200) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status
    resp.json.return_value = body
    resp.raise_for_status = MagicMock()
    if status >= 400:
        resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            message=f"HTTP {status}",
            request=MagicMock(),
            response=resp,
        )
    return resp


def _web_request(**kwargs) -> SearchRequest:
    defaults = dict(query="python async", max_results=5, language="en",
                    safe_search=SafeSearch.MODERATE, time_range=TimeRange.NONE,
                    include_debug=False)
    defaults.update(kwargs)
    return SearchRequest(**defaults)


# ─────────────────────────────────────── build_query_params ──────────────────

class TestBuildQueryParams:
    def test_basic_web_query(self):
        p = build_query_params("python", _CATEGORY_GENERAL, "en", SafeSearch.MODERATE, TimeRange.NONE)
        assert p["q"] == "python"
        assert p["categories"] == _CATEGORY_GENERAL
        assert p["language"] == "en"
        assert p["safesearch"] == 1
        assert p["format"] == "json"
        assert p["pageno"] == 1
        assert "time_range" not in p

    def test_safe_search_off_maps_to_0(self):
        p = build_query_params("q", _CATEGORY_GENERAL, "en", SafeSearch.OFF, TimeRange.NONE)
        assert p["safesearch"] == 0

    def test_safe_search_strict_maps_to_2(self):
        p = build_query_params("q", _CATEGORY_GENERAL, "en", SafeSearch.STRICT, TimeRange.NONE)
        assert p["safesearch"] == 2

    def test_time_range_day_included(self):
        p = build_query_params("q", _CATEGORY_NEWS, "de", SafeSearch.MODERATE, TimeRange.DAY)
        assert p["time_range"] == "day"

    def test_time_range_week(self):
        p = build_query_params("q", _CATEGORY_NEWS, "en", SafeSearch.MODERATE, TimeRange.WEEK)
        assert p["time_range"] == "week"

    def test_time_range_month(self):
        p = build_query_params("q", _CATEGORY_NEWS, "en", SafeSearch.MODERATE, TimeRange.MONTH)
        assert p["time_range"] == "month"

    def test_time_range_year(self):
        p = build_query_params("q", _CATEGORY_NEWS, "en", SafeSearch.MODERATE, TimeRange.YEAR)
        assert p["time_range"] == "year"

    def test_time_range_none_omitted(self):
        p = build_query_params("q", _CATEGORY_GENERAL, "en", SafeSearch.MODERATE, TimeRange.NONE)
        assert "time_range" not in p

    def test_empty_language_defaults_to_en(self):
        p = build_query_params("q", _CATEGORY_GENERAL, "", SafeSearch.MODERATE, TimeRange.NONE)
        assert p["language"] == "en"

    def test_news_category(self):
        p = build_query_params("breaking", _CATEGORY_NEWS, "en", SafeSearch.MODERATE, TimeRange.NONE)
        assert p["categories"] == _CATEGORY_NEWS

    def test_images_category(self):
        p = build_query_params("cats", _CATEGORY_IMAGES, "en", SafeSearch.MODERATE, TimeRange.NONE)
        assert p["categories"] == _CATEGORY_IMAGES

    def test_format_always_json(self):
        p = build_query_params("q", _CATEGORY_GENERAL, "en", SafeSearch.MODERATE, TimeRange.NONE)
        assert p["format"] == "json"

    def test_pageno_always_1(self):
        p = build_query_params("q", _CATEGORY_GENERAL, "en", SafeSearch.MODERATE, TimeRange.NONE)
        assert p["pageno"] == 1


# ─────────────────────────────────────── _parse_results ──────────────────────

class TestParseResults:
    def _r(self, **kwargs) -> dict:
        base = {"title": "T", "url": "https://example.com", "content": "snippet"}
        base.update(kwargs)
        return base

    def test_basic_fields_mapped(self):
        items = _parse_results([self._r()], max_results=10)
        assert len(items) == 1
        assert items[0].title == "T"
        assert items[0].url == "https://example.com"
        assert items[0].snippet == "snippet"

    def test_provider_rank_starts_at_1(self):
        items = _parse_results([self._r(), self._r(url="https://b.com")], max_results=10)
        assert items[0].provider_rank == 1
        assert items[1].provider_rank == 2

    def test_max_results_truncates(self):
        rows = [self._r(url=f"https://example.com/{i}") for i in range(10)]
        items = _parse_results(rows, max_results=3)
        assert len(items) == 3

    def test_pretty_url_used_as_displayed_url(self):
        items = _parse_results([self._r(pretty_url="example.com/foo")], max_results=10)
        assert items[0].displayed_url == "example.com/foo"

    def test_url_fallback_when_no_pretty_url(self):
        items = _parse_results([self._r()], max_results=10)
        assert items[0].displayed_url == "https://example.com"

    def test_engine_maps_to_source(self):
        items = _parse_results([self._r(engine="google")], max_results=10)
        assert items[0].source == "google"

    def test_thumbnail_url_mapped(self):
        items = _parse_results([self._r(thumbnail="https://thumb.img")], max_results=10)
        assert items[0].thumbnail_url == "https://thumb.img"

    def test_thumbnail_none_when_absent(self):
        items = _parse_results([self._r()], max_results=10)
        assert items[0].thumbnail_url is None

    def test_language_mapped(self):
        items = _parse_results([self._r(language="de")], max_results=10)
        assert items[0].language == "de"

    def test_published_at_parsed_from_publishedDate(self):
        items = _parse_results([self._r(publishedDate="2024-03-15T12:00:00")], max_results=10)
        assert items[0].published_at is not None
        assert items[0].published_at.year == 2024
        assert items[0].published_at.month == 3

    def test_published_at_none_when_absent(self):
        items = _parse_results([self._r()], max_results=10)
        assert items[0].published_at is None

    def test_published_at_none_on_bad_date(self):
        items = _parse_results([self._r(publishedDate="not-a-date")], max_results=10)
        assert items[0].published_at is None

    def test_missing_url_row_skipped(self):
        rows = [{"title": "No URL", "content": "x"}, self._r()]
        items = _parse_results(rows, max_results=10)
        assert len(items) == 1
        assert items[0].url == "https://example.com"

    def test_empty_url_row_skipped(self):
        rows = [self._r(url=""), self._r(url="https://ok.com")]
        items = _parse_results(rows, max_results=10)
        assert len(items) == 1

    def test_non_dict_row_skipped(self):
        rows = ["bad", None, self._r()]
        items = _parse_results(rows, max_results=10)
        assert len(items) == 1

    def test_empty_results_list(self):
        assert _parse_results([], max_results=10) == []

    def test_img_src_in_raw_not_in_public_fields(self):
        items = _parse_results([self._r(img_src="https://img.com/photo.jpg")], max_results=10)
        assert "img_src" in items[0].raw
        assert items[0].raw["img_src"] == "https://img.com/photo.jpg"
        # Must NOT leak onto any first-class InternalSearchResult field
        assert not hasattr(items[0], "img_src")

    def test_width_height_in_raw(self):
        items = _parse_results([self._r(width=800, height=600)], max_results=10)
        assert items[0].raw["width"] == 800
        assert items[0].raw["height"] == 600

    def test_raw_empty_when_no_extra_fields(self):
        items = _parse_results([self._r()], max_results=10)
        assert items[0].raw == {}

    def test_rank_assigned_after_skipping_bad_rows(self):
        rows = [
            {"title": "skip", "content": "x"},  # no url → skipped
            self._r(url="https://a.com"),
            self._r(url="https://b.com"),
        ]
        items = _parse_results(rows, max_results=10)
        # Rank is determined by iteration position, not source index
        assert items[0].provider_rank == 2
        assert items[1].provider_rank == 3


# ─────────────────────────────────────── _parse_date ─────────────────────────

class TestParseDate:
    def test_iso_without_tz(self):
        dt = _parse_date("2024-01-15T08:30:00")
        assert dt is not None
        assert dt.tzinfo == timezone.utc
        assert dt.year == 2024

    def test_iso_with_Z_suffix(self):
        dt = _parse_date("2024-06-01T00:00:00Z")
        assert dt is not None
        assert dt.year == 2024

    def test_none_input(self):
        assert _parse_date(None) is None

    def test_empty_string(self):
        assert _parse_date("") is None

    def test_garbage_string(self):
        assert _parse_date("not-a-date") is None

    def test_partial_date(self):
        # Some SearXNG engines return just a date
        dt = _parse_date("2024-03-15")
        assert dt is not None


# ─────────────────────────────────────── _extract_raw ────────────────────────

class TestExtractRaw:
    def test_img_src_extracted(self):
        raw = _extract_raw({"url": "x", "img_src": "https://img.png", "title": "t"})
        assert raw["img_src"] == "https://img.png"
        assert "url" not in raw
        assert "title" not in raw

    def test_width_height_extracted(self):
        raw = _extract_raw({"url": "x", "width": 640, "height": 480})
        assert raw["width"] == 640
        assert raw["height"] == 480

    def test_unknown_keys_not_extracted(self):
        raw = _extract_raw({"url": "x", "some_weird_key": "v"})
        assert "some_weird_key" not in raw

    def test_empty_dict(self):
        assert _extract_raw({}) == {}


# ─────────────────────────────────────── SearXNGProvider: HTTP integration ───
# All HTTP calls are mocked; no real network traffic.

class TestSearXNGProviderHttp:

    @pytest.mark.asyncio
    async def test_search_web_success(self):
        p = _provider()
        body = {
            "results": [
                {"title": "Python", "url": "https://python.org", "content": "Programming language"},
                {"title": "Docs", "url": "https://docs.python.org", "content": "Documentation"},
            ],
            "number_of_results": 2,
        }
        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_response(body)):
            req = _web_request(query="python")
            bucket = await p.search_web(req)

        assert bucket.error is None
        assert len(bucket.items) == 2
        assert bucket.items[0].title == "Python"
        assert bucket.items[0].url == "https://python.org"
        assert bucket.total_estimated == 2
        assert bucket.provider_id == "searxng"

    @pytest.mark.asyncio
    async def test_search_news_uses_news_category(self):
        p = _provider()
        body = {"results": [{"title": "News", "url": "https://news.com", "content": "item"}]}
        captured_params = {}

        async def fake_get(url, *, params, headers, timeout):
            captured_params.update(params)
            return _mock_response(body)

        with patch.object(p._client, "get", side_effect=fake_get):
            req = NewsSearchRequest(query="elections")
            bucket = await p.search_news(req)

        assert captured_params["categories"] == _CATEGORY_NEWS
        assert bucket.error is None

    @pytest.mark.asyncio
    async def test_search_images_uses_images_category(self):
        p = _provider()
        body = {"results": [{"title": "Cat", "url": "https://cat.com", "content": "", "img_src": "https://cat.jpg"}]}
        captured_params = {}

        async def fake_get(url, *, params, headers, timeout):
            captured_params.update(params)
            return _mock_response(body)

        with patch.object(p._client, "get", side_effect=fake_get):
            req = ImageSearchRequest(query="cute cats")
            bucket = await p.search_images(req)

        assert captured_params["categories"] == _CATEGORY_IMAGES
        assert bucket.items[0].raw.get("img_src") == "https://cat.jpg"

    @pytest.mark.asyncio
    async def test_timeout_is_passed_to_get(self):
        p = _provider(timeout_s=7.5)
        body = {"results": []}
        captured_kwargs = {}

        async def fake_get(url, *, params, headers, timeout):
            captured_kwargs["timeout"] = timeout
            return _mock_response(body)

        with patch.object(p._client, "get", side_effect=fake_get):
            await p.search_web(_web_request())

        assert captured_kwargs["timeout"] == 7.5

    @pytest.mark.asyncio
    async def test_api_key_in_auth_header(self):
        p = SearXNGProvider(client=httpx.AsyncClient(), base_url="http://s.local", api_key="secret")
        body = {"results": []}
        captured_headers = {}

        async def fake_get(url, *, params, headers, timeout):
            captured_headers.update(headers)
            return _mock_response(body)

        with patch.object(p._client, "get", side_effect=fake_get):
            await p.search_web(_web_request())

        assert captured_headers.get("Authorization") == "Bearer secret"

    @pytest.mark.asyncio
    async def test_no_api_key_no_auth_header(self):
        p = _provider()
        body = {"results": []}
        captured_headers = {}

        async def fake_get(url, *, params, headers, timeout):
            captured_headers.update(headers)
            return _mock_response(body)

        with patch.object(p._client, "get", side_effect=fake_get):
            await p.search_web(_web_request())

        assert "Authorization" not in captured_headers

    @pytest.mark.asyncio
    async def test_raw_response_included_when_debug(self):
        p = _provider()
        body = {"results": [{"title": "T", "url": "https://x.com", "content": "c"}], "extra": "data"}

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_response(body)):
            req = _web_request(include_debug=True)
            bucket = await p.search_web(req)

        assert bucket.raw_response is not None
        assert bucket.raw_response["extra"] == "data"

    @pytest.mark.asyncio
    async def test_raw_response_none_when_not_debug(self):
        p = _provider()
        body = {"results": []}

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_response(body)):
            bucket = await p.search_web(_web_request(include_debug=False))

        assert bucket.raw_response is None

    @pytest.mark.asyncio
    async def test_empty_results_returns_valid_bucket(self):
        p = _provider()
        body = {"results": []}

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_response(body)):
            bucket = await p.search_web(_web_request())

        assert bucket.error is None
        assert bucket.items == []

    # ── failure paths ─────────────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_timeout_returns_error_bucket(self):
        p = _provider()

        with patch.object(
            p._client, "get",
            new_callable=AsyncMock,
            side_effect=httpx.TimeoutException("timed out"),
        ):
            bucket = await p.search_web(_web_request())

        assert bucket.error is not None
        assert bucket.provider_error.code == ProviderErrorCode.TIMEOUT
        assert bucket.provider_error.retryable is True
        assert bucket.items == []

    @pytest.mark.asyncio
    async def test_http_429_returns_upstream_error_bucket(self):
        p = _provider()
        resp = _mock_response({}, status=429)

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=resp):
            bucket = await p.search_web(_web_request())

        assert bucket.provider_error.code == ProviderErrorCode.UPSTREAM_HTTP_ERROR
        assert bucket.provider_error.http_status == 429

    @pytest.mark.asyncio
    async def test_http_500_returns_upstream_error_bucket(self):
        p = _provider()
        resp = _mock_response({}, status=500)

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=resp):
            bucket = await p.search_web(_web_request())

        assert bucket.provider_error.code == ProviderErrorCode.UPSTREAM_HTTP_ERROR

    @pytest.mark.asyncio
    async def test_malformed_json_returns_parse_error(self):
        p = _provider()
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 200
        resp.raise_for_status = MagicMock()
        resp.json.side_effect = ValueError("Expecting value")

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=resp):
            bucket = await p.search_web(_web_request())

        assert bucket.provider_error.code == ProviderErrorCode.PARSE_ERROR
        assert "JSON" in bucket.error

    @pytest.mark.asyncio
    async def test_missing_results_key_returns_parse_error(self):
        p = _provider()
        body = {"something_else": []}  # no "results" key

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_response(body)):
            bucket = await p.search_web(_web_request())

        assert bucket.provider_error.code == ProviderErrorCode.PARSE_ERROR

    @pytest.mark.asyncio
    async def test_results_not_list_returns_parse_error(self):
        p = _provider()
        body = {"results": "oops"}

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_response(body)):
            bucket = await p.search_web(_web_request())

        assert bucket.provider_error.code == ProviderErrorCode.PARSE_ERROR


# ─────────────────────────────────────── health ──────────────────────────────

class TestSearXNGHealth:

    @pytest.mark.asyncio
    async def test_no_base_url_returns_down(self):
        p = SearXNGProvider(client=httpx.AsyncClient(), base_url="")
        h = await p.health()
        assert h.status == ProviderHealthStatus.DOWN
        assert h.available is False
        assert "not configured" in h.last_error

    @pytest.mark.asyncio
    async def test_healthy_instance_returns_ok(self):
        p = _provider()
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 200

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=resp):
            h = await p.health()

        assert h.status == ProviderHealthStatus.OK
        assert h.available is True
        assert h.latency_ms is not None

    @pytest.mark.asyncio
    async def test_500_returns_degraded(self):
        p = _provider()
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 503

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=resp):
            h = await p.health()

        assert h.status == ProviderHealthStatus.DEGRADED
        assert h.available is False

    @pytest.mark.asyncio
    async def test_connection_error_returns_down(self):
        p = _provider()

        with patch.object(
            p._client, "get",
            new_callable=AsyncMock,
            side_effect=httpx.ConnectError("refused"),
        ):
            h = await p.health()

        assert h.status == ProviderHealthStatus.DOWN
        assert h.available is False
        assert h.last_error is not None


# ─────────────────────────────────────── capabilities / identity ──────────────

class TestSearXNGCapabilities:

    def test_provider_id(self):
        assert _provider().provider_id == "searxng"

    def test_requires_no_api_key(self):
        assert _provider().requires_api_key is False

    def test_available_with_base_url(self):
        assert _provider().is_available() is True

    def test_unavailable_without_base_url(self):
        assert SearXNGProvider(client=httpx.AsyncClient(), base_url="").is_available() is False

    def test_all_three_verticals_declared(self):
        caps = _provider().get_capabilities()
        verticals = {c.vertical for c in caps}
        assert Vertical.WEB in verticals
        assert Vertical.NEWS in verticals
        assert Vertical.IMAGES in verticals

    def test_web_supports_safe_search(self):
        cap = next(c for c in _provider().get_capabilities() if c.vertical == Vertical.WEB)
        assert cap.supports_safe_search is True

    def test_web_supports_time_range(self):
        cap = next(c for c in _provider().get_capabilities() if c.vertical == Vertical.WEB)
        assert cap.supports_time_range is True

    def test_news_supports_time_range(self):
        cap = next(c for c in _provider().get_capabilities() if c.vertical == Vertical.NEWS)
        assert cap.supports_time_range is True

    def test_images_no_time_range(self):
        cap = next(c for c in _provider().get_capabilities() if c.vertical == Vertical.IMAGES)
        assert cap.supports_time_range is False

    def test_get_info_returns_all_three_capabilities(self):
        info = _provider().get_info()
        assert set(info.capabilities) == {"web", "news", "images"}
