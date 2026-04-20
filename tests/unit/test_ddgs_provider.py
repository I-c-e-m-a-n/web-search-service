# ---------------------------------------------------------------------------
# tests/unit/test_ddgs_provider.py
#
# Unit tests for DDGSProvider (app/providers/ddg.py):
#   - build_ddgs_params  — canonical → DDGS API param mapping
#   - _parse_ddgs_results — DDGS JSON → InternalSearchResult normalization
#   - _ddgs_parse_date   — date string parsing
#   - DDGSProvider        — mocked HTTP: success and all failure paths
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
from app.providers.ddg import (
    DDGSProvider,
    _ddgs_parse_date,
    _parse_ddgs_results,
    build_ddgs_params,
    _DDGS_PATH_WEB,
    _DDGS_PATH_NEWS,
    _DDGS_PATH_IMAGES,
)


# ─────────────────────────────────────── helpers ─────────────────────────────

def _provider(base_url: str = "http://ddgs.local", timeout_s: float = 10.0) -> DDGSProvider:
    return DDGSProvider(
        client=httpx.AsyncClient(),
        base_url=base_url,
        timeout_s=timeout_s,
    )


def _mock_resp(body, status: int = 200) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status
    resp.json.return_value = body
    resp.raise_for_status = MagicMock()
    if status >= 400:
        resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            message=f"HTTP {status}", request=MagicMock(), response=resp,
        )
    return resp


def _web_req(**kw) -> SearchRequest:
    defaults = dict(query="test query", max_results=5, language="en",
                    safe_search=SafeSearch.MODERATE, time_range=TimeRange.NONE,
                    include_debug=False)
    defaults.update(kw)
    return SearchRequest(**defaults)


# ─────────────────────────────────────── build_ddgs_params ───────────────────

class TestBuildDdgsParams:
    def test_basic_fields(self):
        p = build_ddgs_params("python", SafeSearch.MODERATE, TimeRange.NONE, 10)
        assert p["q"] == "python"
        assert p["max_results"] == 10
        assert p["safesearch"] == "moderate"
        assert "timelimit" not in p

    def test_safe_off(self):
        p = build_ddgs_params("q", SafeSearch.OFF, TimeRange.NONE, 5)
        assert p["safesearch"] == "off"

    def test_safe_strict(self):
        p = build_ddgs_params("q", SafeSearch.STRICT, TimeRange.NONE, 5)
        assert p["safesearch"] == "strict"

    def test_time_day_maps_to_d(self):
        p = build_ddgs_params("q", SafeSearch.MODERATE, TimeRange.DAY, 5)
        assert p["timelimit"] == "d"

    def test_time_week_maps_to_w(self):
        p = build_ddgs_params("q", SafeSearch.MODERATE, TimeRange.WEEK, 5)
        assert p["timelimit"] == "w"

    def test_time_month_maps_to_m(self):
        p = build_ddgs_params("q", SafeSearch.MODERATE, TimeRange.MONTH, 5)
        assert p["timelimit"] == "m"

    def test_time_year_maps_to_y(self):
        p = build_ddgs_params("q", SafeSearch.MODERATE, TimeRange.YEAR, 5)
        assert p["timelimit"] == "y"

    def test_time_none_omits_timelimit(self):
        p = build_ddgs_params("q", SafeSearch.MODERATE, TimeRange.NONE, 5)
        assert "timelimit" not in p

    def test_max_results_passed_through(self):
        p = build_ddgs_params("q", SafeSearch.MODERATE, TimeRange.NONE, 42)
        assert p["max_results"] == 42


# ─────────────────────────────────────── _parse_ddgs_results ─────────────────

class TestParseDdgsResults:
    def _web(self, **kw) -> dict:
        base = {"title": "Python", "href": "https://python.org", "body": "programming language"}
        base.update(kw)
        return base

    def _news(self, **kw) -> dict:
        base = {"title": "News", "url": "https://news.com/story", "body": "breaking news",
                "source": "BBC", "date": "2024-05-01T12:00:00"}
        base.update(kw)
        return base

    def _image(self, **kw) -> dict:
        base = {"title": "Cat", "url": "https://example.com/cat-page",
                "image": "https://img.com/cat.jpg", "thumbnail": "https://img.com/cat-thumb.jpg",
                "width": 800, "height": 600}
        base.update(kw)
        return base

    # web vertical
    def test_web_url_from_href(self):
        items = _parse_ddgs_results([self._web()], 10, "web")
        assert items[0].url == "https://python.org"

    def test_web_title_and_snippet(self):
        items = _parse_ddgs_results([self._web()], 10, "web")
        assert items[0].title == "Python"
        assert items[0].snippet == "programming language"

    def test_web_skips_missing_href(self):
        rows = [{"title": "bad", "body": "x"}, self._web()]
        items = _parse_ddgs_results(rows, 10, "web")
        assert len(items) == 1

    def test_web_rank_starts_at_1(self):
        rows = [self._web(), self._web(href="https://b.com")]
        items = _parse_ddgs_results(rows, 10, "web")
        assert items[0].provider_rank == 1
        assert items[1].provider_rank == 2

    def test_web_max_results_truncates(self):
        rows = [self._web(href=f"https://x.com/{i}") for i in range(10)]
        items = _parse_ddgs_results(rows, 3, "web")
        assert len(items) == 3

    # news vertical
    def test_news_url_from_url_field(self):
        items = _parse_ddgs_results([self._news()], 10, "news")
        assert items[0].url == "https://news.com/story"

    def test_news_source_mapped(self):
        items = _parse_ddgs_results([self._news()], 10, "news")
        assert items[0].source == "BBC"

    def test_news_published_at_parsed(self):
        items = _parse_ddgs_results([self._news()], 10, "news")
        assert items[0].published_at is not None
        assert items[0].published_at.year == 2024

    def test_news_published_at_none_on_missing(self):
        r = self._news()
        del r["date"]
        items = _parse_ddgs_results([r], 10, "news")
        assert items[0].published_at is None

    def test_news_skips_missing_url(self):
        r = {"title": "bad", "body": "x"}
        items = _parse_ddgs_results([r], 10, "news")
        assert len(items) == 0

    # images vertical
    def test_images_url_from_url_field(self):
        items = _parse_ddgs_results([self._image()], 10, "images")
        assert items[0].url == "https://example.com/cat-page"

    def test_images_thumbnail_mapped(self):
        items = _parse_ddgs_results([self._image()], 10, "images")
        assert items[0].thumbnail_url == "https://img.com/cat-thumb.jpg"

    def test_images_image_in_raw(self):
        items = _parse_ddgs_results([self._image()], 10, "images")
        assert items[0].raw.get("image") == "https://img.com/cat.jpg"

    def test_images_width_height_in_raw(self):
        items = _parse_ddgs_results([self._image()], 10, "images")
        assert items[0].raw["width"] == 800
        assert items[0].raw["height"] == 600

    def test_images_raw_not_on_public_fields(self):
        items = _parse_ddgs_results([self._image()], 10, "images")
        assert not hasattr(items[0], "image")

    def test_images_skips_missing_url(self):
        r = {"title": "no url", "image": "x.jpg"}
        items = _parse_ddgs_results([r], 10, "images")
        assert len(items) == 0

    # shared
    def test_non_dict_rows_skipped(self):
        rows = ["bad", None, self._web()]
        items = _parse_ddgs_results(rows, 10, "web")
        assert len(items) == 1

    def test_empty_list(self):
        assert _parse_ddgs_results([], 10, "web") == []

    def test_web_no_raw_fields_for_non_image(self):
        items = _parse_ddgs_results([self._web()], 10, "web")
        assert items[0].raw == {}


# ─────────────────────────────────────── _ddgs_parse_date ────────────────────

class TestDdgsParsDate:
    def test_iso_without_tz(self):
        dt = _ddgs_parse_date("2024-03-10T08:00:00")
        assert dt is not None
        assert dt.tzinfo == timezone.utc
        assert dt.year == 2024

    def test_iso_with_Z(self):
        dt = _ddgs_parse_date("2024-06-15T00:00:00Z")
        assert dt is not None

    def test_none_input(self):
        assert _ddgs_parse_date(None) is None

    def test_empty_string(self):
        assert _ddgs_parse_date("") is None

    def test_garbage(self):
        assert _ddgs_parse_date("not-a-date") is None


# ─────────────────────────────────────── DDGSProvider: identity ──────────────

class TestDdgsIdentity:
    def test_provider_id(self):
        assert _provider().provider_id == "ddgs"

    def test_requires_no_api_key(self):
        assert _provider().requires_api_key is False

    def test_available_with_base_url(self):
        assert _provider().is_available() is True

    def test_unavailable_without_base_url(self):
        assert DDGSProvider(client=httpx.AsyncClient(), base_url="").is_available() is False

    def test_all_three_verticals_declared(self):
        verticals = {c.vertical for c in _provider().get_capabilities()}
        assert Vertical.WEB in verticals
        assert Vertical.NEWS in verticals
        assert Vertical.IMAGES in verticals

    def test_web_supports_time_range(self):
        cap = next(c for c in _provider().get_capabilities() if c.vertical == Vertical.WEB)
        assert cap.supports_time_range is True

    def test_images_no_time_range(self):
        cap = next(c for c in _provider().get_capabilities() if c.vertical == Vertical.IMAGES)
        assert cap.supports_time_range is False

    def test_get_info_capabilities(self):
        info = _provider().get_info()
        assert set(info.capabilities) == {"web", "news", "images"}


# ─────────────────────────────────────── DDGSProvider: HTTP ──────────────────

class TestDdgsHttp:

    @pytest.mark.asyncio
    async def test_search_web_success(self):
        p = _provider()
        data = [
            {"title": "Python", "href": "https://python.org", "body": "Lang"},
            {"title": "Docs", "href": "https://docs.python.org", "body": "Docs"},
        ]
        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_resp(data)):
            bucket = await p.search_web(_web_req(query="python"))

        assert bucket.error is None
        assert len(bucket.items) == 2
        assert bucket.items[0].url == "https://python.org"
        assert bucket.provider_id == "ddgs"

    @pytest.mark.asyncio
    async def test_search_web_hits_search_path(self):
        p = _provider()
        captured = {}

        async def fake_get(url, *, params, headers, timeout):
            captured["url"] = url
            return _mock_resp([])

        with patch.object(p._client, "get", side_effect=fake_get):
            await p.search_web(_web_req())

        assert captured["url"].endswith(_DDGS_PATH_WEB)

    @pytest.mark.asyncio
    async def test_search_news_hits_news_path(self):
        p = _provider()
        captured = {}

        async def fake_get(url, *, params, headers, timeout):
            captured["url"] = url
            return _mock_resp([])

        with patch.object(p._client, "get", side_effect=fake_get):
            await p.search_news(NewsSearchRequest(query="elections"))

        assert captured["url"].endswith(_DDGS_PATH_NEWS)

    @pytest.mark.asyncio
    async def test_search_images_hits_images_path(self):
        p = _provider()
        captured = {}

        async def fake_get(url, *, params, headers, timeout):
            captured["url"] = url
            return _mock_resp([])

        with patch.object(p._client, "get", side_effect=fake_get):
            await p.search_images(ImageSearchRequest(query="cats"))

        assert captured["url"].endswith(_DDGS_PATH_IMAGES)

    @pytest.mark.asyncio
    async def test_timeout_passed_to_get(self):
        p = _provider(timeout_s=7.7)
        captured = {}

        async def fake_get(url, *, params, headers, timeout):
            captured["timeout"] = timeout
            return _mock_resp([])

        with patch.object(p._client, "get", side_effect=fake_get):
            await p.search_web(_web_req())

        assert captured["timeout"] == 7.7

    @pytest.mark.asyncio
    async def test_params_forwarded(self):
        p = _provider()
        captured = {}

        async def fake_get(url, *, params, headers, timeout):
            captured.update(params)
            return _mock_resp([])

        with patch.object(p._client, "get", side_effect=fake_get):
            await p.search_web(_web_req(query="async python", max_results=7,
                                        safe_search=SafeSearch.STRICT))

        assert captured["q"] == "async python"
        assert captured["max_results"] == 7
        assert captured["safesearch"] == "strict"

    @pytest.mark.asyncio
    async def test_raw_response_in_debug_mode(self):
        p = _provider()
        data = [{"title": "T", "href": "https://x.com", "body": "s"}]

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_resp(data)):
            bucket = await p.search_web(_web_req(include_debug=True))

        assert bucket.raw_response is not None
        assert "results" in bucket.raw_response

    @pytest.mark.asyncio
    async def test_raw_response_none_without_debug(self):
        p = _provider()
        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_resp([])):
            bucket = await p.search_web(_web_req(include_debug=False))

        assert bucket.raw_response is None

    @pytest.mark.asyncio
    async def test_total_estimated_set(self):
        p = _provider()
        data = [{"title": "T", "href": "https://x.com", "body": "s"}] * 3
        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_resp(data)):
            bucket = await p.search_web(_web_req())

        assert bucket.total_estimated == 3

    @pytest.mark.asyncio
    async def test_empty_results_valid_bucket(self):
        p = _provider()
        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=_mock_resp([])):
            bucket = await p.search_web(_web_req())

        assert bucket.error is None
        assert bucket.items == []

    # ── failure paths ─────────────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_timeout_returns_error_bucket(self):
        p = _provider()
        with patch.object(p._client, "get", new_callable=AsyncMock,
                          side_effect=httpx.TimeoutException("timed out")):
            bucket = await p.search_web(_web_req())

        assert bucket.provider_error.code == ProviderErrorCode.TIMEOUT
        assert bucket.provider_error.retryable is True
        assert bucket.items == []

    @pytest.mark.asyncio
    async def test_http_429_returns_upstream_error(self):
        p = _provider()
        with patch.object(p._client, "get", new_callable=AsyncMock,
                          return_value=_mock_resp({}, status=429)):
            bucket = await p.search_web(_web_req())

        assert bucket.provider_error.code == ProviderErrorCode.UPSTREAM_HTTP_ERROR
        assert bucket.provider_error.http_status == 429

    @pytest.mark.asyncio
    async def test_http_500_returns_upstream_error(self):
        p = _provider()
        with patch.object(p._client, "get", new_callable=AsyncMock,
                          return_value=_mock_resp({}, status=500)):
            bucket = await p.search_web(_web_req())

        assert bucket.provider_error.code == ProviderErrorCode.UPSTREAM_HTTP_ERROR

    @pytest.mark.asyncio
    async def test_malformed_json_returns_parse_error(self):
        p = _provider()
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 200
        resp.raise_for_status = MagicMock()
        resp.json.side_effect = ValueError("bad json")

        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=resp):
            bucket = await p.search_web(_web_req())

        assert bucket.provider_error.code == ProviderErrorCode.PARSE_ERROR

    @pytest.mark.asyncio
    async def test_response_not_list_returns_parse_error(self):
        p = _provider()
        with patch.object(p._client, "get", new_callable=AsyncMock,
                          return_value=_mock_resp({"error": "bad schema"})):
            bucket = await p.search_web(_web_req())

        assert bucket.provider_error.code == ProviderErrorCode.PARSE_ERROR

    @pytest.mark.asyncio
    async def test_connection_error_returns_unknown(self):
        p = _provider()
        with patch.object(p._client, "get", new_callable=AsyncMock,
                          side_effect=httpx.ConnectError("refused")):
            bucket = await p.search_web(_web_req())

        assert bucket.provider_error.code == ProviderErrorCode.UNKNOWN


# ─────────────────────────────────────── DDGSProvider: health ────────────────

class TestDdgsHealth:

    @pytest.mark.asyncio
    async def test_no_base_url_returns_down(self):
        p = DDGSProvider(client=httpx.AsyncClient(), base_url="")
        h = await p.health()
        assert h.status == ProviderHealthStatus.DOWN
        assert "not configured" in h.last_error

    @pytest.mark.asyncio
    async def test_healthy_instance(self):
        p = _provider()
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 200
        with patch.object(p._client, "get", new_callable=AsyncMock, return_value=resp):
            h = await p.health()
        assert h.status == ProviderHealthStatus.OK
        assert h.available is True

    @pytest.mark.asyncio
    async def test_5xx_returns_degraded(self):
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
        with patch.object(p._client, "get", new_callable=AsyncMock,
                          side_effect=httpx.ConnectError("refused")):
            h = await p.health()
        assert h.status == ProviderHealthStatus.DOWN
        assert h.last_error is not None
