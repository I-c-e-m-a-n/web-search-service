# ---------------------------------------------------------------------------
# tests/integration/test_search_v1_routes.py
#
# Contract + integration tests for:
#   POST /v1/search/web
#   POST /v1/search/news
#   POST /v1/search/images
#
# Strategy:
#   - All provider I/O is mocked at the ProviderRouter level via DI.
#   - Tests are deterministic: no network calls, no live registry.
#   - SearchService is constructed with a controlled FakeRouter.
#   - Envelope schema is verified structurally (required keys present,
#     types correct) for every success response.
# ---------------------------------------------------------------------------
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.enums import Provider, SafeSearch, TimeRange, Vertical
from app.models.images import ImageSearchRequest
from app.models.news import NewsSearchRequest
from app.models.provider import ProviderCapability, ProviderHealth, ProviderHealthStatus
from app.models.search import InternalSearchResult, ProviderBucket, SearchRequest
from app.providers.base import BaseSearchProvider
from app.providers.router import ProviderRouter
from app.services.search_service import SearchService


# ─────────────────────────────────────── fake infrastructure ─────────────────

def _make_items(n: int, provider_id: str = "fake", url_prefix: str = "https://example.com") -> list[InternalSearchResult]:
    return [
        InternalSearchResult(
            title=f"Result {i}",
            url=f"{url_prefix}/{provider_id}/{i}",
            snippet=f"Snippet {i}",
            provider_rank=i,
        )
        for i in range(1, n + 1)
    ]


def _ok_bucket(provider_id: str = "fake", n: int = 3, url_prefix: str = "https://example.com") -> ProviderBucket:
    return ProviderBucket(provider_id=provider_id, items=_make_items(n, provider_id, url_prefix), elapsed_ms=20.0)


def _error_bucket(provider_id: str = "fake", msg: str = "upstream error") -> ProviderBucket:
    return ProviderBucket(provider_id=provider_id, error=msg, elapsed_ms=5.0)


class FakeProvider(BaseSearchProvider):
    """Stub provider for DI-level injection in integration tests."""

    def __init__(
        self,
        pid: str,
        *,
        verticals: list[Vertical] | None = None,
        web_bucket: ProviderBucket | None = None,
        news_bucket: ProviderBucket | None = None,
        images_bucket: ProviderBucket | None = None,
    ) -> None:
        self._pid = pid
        self._verticals = verticals or [Vertical.WEB]
        self._web_bucket = web_bucket or _ok_bucket(pid)
        self._news_bucket = news_bucket or _ok_bucket(pid)
        self._images_bucket = images_bucket or _ok_bucket(pid)

    @property
    def provider_id(self) -> str:
        return self._pid

    @property
    def display_name(self) -> str:
        return self._pid

    @property
    def description(self) -> str:
        return f"Fake {self._pid}"

    def is_available(self) -> bool:
        return True

    def get_capabilities(self) -> list[ProviderCapability]:
        return [ProviderCapability(vertical=v) for v in self._verticals]

    async def health(self) -> ProviderHealth:
        return ProviderHealth(provider_id=self._pid, status=ProviderHealthStatus.OK, available=True)

    async def search_web(self, request: SearchRequest) -> ProviderBucket:
        return self._web_bucket

    async def search_news(self, request: NewsSearchRequest) -> ProviderBucket:
        return self._news_bucket

    async def search_images(self, request: ImageSearchRequest) -> ProviderBucket:
        return self._images_bucket


def _service_with(provider: FakeProvider) -> SearchService:
    from app.core.config import get_settings
    router = ProviderRouter(providers=[provider])
    return SearchService(router=router, settings=get_settings())


# ─────────────────────────────────────── fixtures ────────────────────────────

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


# ─────────────────────────────────────── /v1/search/web ──────────────────────

class TestWebRoute:

    def test_missing_query_returns_422(self, client):
        resp = client.post("/v1/search/web", json={})
        assert resp.status_code == 422

    def test_blank_query_returns_422(self, client):
        resp = client.post("/v1/search/web", json={"query": "   "})
        assert resp.status_code == 422

    def test_max_results_zero_returns_422(self, client):
        resp = client.post("/v1/search/web", json={"query": "test", "max_results": 0})
        assert resp.status_code == 422

    def test_max_results_over_limit_returns_422(self, client):
        resp = client.post("/v1/search/web", json={"query": "test", "max_results": 101})
        assert resp.status_code == 422

    def test_success_returns_200(self, client):
        service = _service_with(FakeProvider("ddg", verticals=[Vertical.WEB]))
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search/web", json={"query": "python"})
        assert resp.status_code == 200

    def test_envelope_schema(self, client):
        service = _service_with(FakeProvider("ddg", verticals=[Vertical.WEB]))
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search/web", json={"query": "test"})
        body = resp.json()
        assert "request_id" in body
        assert "provider_used" in body
        assert "took_ms" in body
        assert "meta" in body
        assert "data" in body
        assert "errors" in body

    def test_meta_fields(self, client):
        service = _service_with(FakeProvider("ddg", verticals=[Vertical.WEB]))
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search/web", json={"query": "test", "language": "de"})
        meta = resp.json()["meta"]
        assert meta["query"] == "test"
        assert meta["language"] == "de"
        assert "providers_queried" in meta
        assert "providers_succeeded" in meta
        assert "total_results" in meta

    def test_normalized_result_schema(self, client):
        service = _service_with(FakeProvider("ddg", verticals=[Vertical.WEB]))
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search/web", json={"query": "test"})
        items = resp.json()["data"]
        assert len(items) > 0
        item = items[0]
        for field in ("rank", "title", "url", "snippet", "score", "display_url", "provider_rank"):
            assert field in item, f"missing field: {field}"

    def test_max_results_respected(self, client):
        provider = FakeProvider("ddg", verticals=[Vertical.WEB], web_bucket=_ok_bucket("ddg", n=10))
        service = _service_with(provider)
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search/web", json={"query": "test", "max_results": 3})
        assert len(resp.json()["data"]) <= 3

    def test_provider_failed_returns_5xx(self, client):
        provider = FakeProvider("ddg", verticals=[Vertical.WEB], web_bucket=_error_bucket("ddg"))
        service = _service_with(provider)
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search/web", json={"query": "test"})
        assert resp.status_code in (502, 503)

    def test_blocked_domain_filtered_out(self, client):
        bucket = ProviderBucket(
            provider_id="ddg",
            items=_make_items(3, "ddg", "https://pinterest.com") + _make_items(2, "ddg", "https://python.org"),
            elapsed_ms=20.0,
        )
        provider = FakeProvider("ddg", verticals=[Vertical.WEB], web_bucket=bucket)
        service = _service_with(provider)
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search/web", json={
                "query": "test",
                "blocked_domains": ["pinterest.com"],
            })
        urls = [r["url"] for r in resp.json()["data"]]
        assert all("pinterest.com" not in u for u in urls)

    def test_domain_allowlist_keeps_only_allowed(self, client):
        bucket = ProviderBucket(
            provider_id="ddg",
            items=_make_items(3, "ddg", "https://reddit.com") + _make_items(2, "ddg", "https://arxiv.org"),
            elapsed_ms=20.0,
        )
        provider = FakeProvider("ddg", verticals=[Vertical.WEB], web_bucket=bucket)
        service = _service_with(provider)
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search/web", json={
                "query": "ml papers",
                "domain_allowlist": ["arxiv.org"],
            })
        urls = [r["url"] for r in resp.json()["data"]]
        assert all("arxiv.org" in u for u in urls)

    def test_include_raw_provider_payload_populates_debug(self, client):
        provider = FakeProvider("ddg", verticals=[Vertical.WEB])
        provider._web_bucket = ProviderBucket(
            provider_id="ddg",
            items=_make_items(1, "ddg"),
            elapsed_ms=5.0,
            raw_response={"results": ["raw"]},
        )
        service = _service_with(provider)
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search/web", json={
                "query": "test",
                "include_raw_provider_payload": True,
            })
        body = resp.json()
        assert body["debug"] is not None
        assert "provider_raw" in body["debug"]

    def test_rank_starts_at_1_and_is_contiguous(self, client):
        provider = FakeProvider("ddg", verticals=[Vertical.WEB], web_bucket=_ok_bucket("ddg", n=5))
        service = _service_with(provider)
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search/web", json={"query": "test", "max_results": 5})
        ranks = [r["rank"] for r in resp.json()["data"]]
        assert ranks == list(range(1, len(ranks) + 1))

    def test_legacy_path_still_works(self, client):
        service = _service_with(FakeProvider("ddg", verticals=[Vertical.WEB]))
        with patch("app.api.search.get_search_service", return_value=service):
            resp = client.post("/v1/search", json={"query": "test"})
        assert resp.status_code == 200


# ─────────────────────────────────────── /v1/search/news ─────────────────────

class TestNewsRoute:

    def test_missing_query_returns_422(self, client):
        resp = client.post("/v1/search/news", json={})
        assert resp.status_code == 422

    def test_blank_query_returns_422(self, client):
        resp = client.post("/v1/search/news", json={"query": "  "})
        assert resp.status_code == 422

    def test_success_returns_200(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.NEWS])
        service = _service_with(provider)
        with patch("app.api.news.get_news_service", return_value=service):
            resp = client.post("/v1/search/news", json={"query": "ai news"})
        assert resp.status_code == 200

    def test_envelope_schema(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.NEWS])
        service = _service_with(provider)
        with patch("app.api.news.get_news_service", return_value=service):
            resp = client.post("/v1/search/news", json={"query": "test"})
        body = resp.json()
        assert "request_id" in body
        assert "provider_used" in body
        assert "took_ms" in body
        assert "meta" in body
        assert "data" in body
        assert "errors" in body

    def test_meta_vertical_is_news(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.NEWS])
        service = _service_with(provider)
        with patch("app.api.news.get_news_service", return_value=service):
            resp = client.post("/v1/search/news", json={"query": "test"})
        assert resp.json()["meta"]["vertical"] == "news"

    def test_meta_has_safe_search_and_time_range(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.NEWS])
        service = _service_with(provider)
        with patch("app.api.news.get_news_service", return_value=service):
            resp = client.post("/v1/search/news", json={
                "query": "test",
                "safe_search": "strict",
                "time_range": "week",
            })
        meta = resp.json()["meta"]
        assert meta["safe_search"] == "strict"
        assert meta["time_range"] == "week"

    def test_uses_news_vertical_not_web(self, client):
        """Verifies execute_news is called (not execute), so search_news is dispatched."""
        provider = FakeProvider("searxng", verticals=[Vertical.NEWS])
        called_with: list = []
        original = provider.search_news

        async def spy(req):
            called_with.append("news")
            return await original(req)

        provider.search_news = spy
        service = _service_with(provider)
        with patch("app.api.news.get_news_service", return_value=service):
            client.post("/v1/search/news", json={"query": "test"})

        assert called_with == ["news"]

    def test_blocked_domain_filtered(self, client):
        items = (
            _make_items(2, "searxng", "https://dailymail.co.uk")
            + _make_items(2, "searxng", "https://bbc.com")
        )
        bucket = ProviderBucket(provider_id="searxng", items=items, elapsed_ms=15.0)
        provider = FakeProvider("searxng", verticals=[Vertical.NEWS], news_bucket=bucket)
        service = _service_with(provider)
        with patch("app.api.news.get_news_service", return_value=service):
            resp = client.post("/v1/search/news", json={
                "query": "news",
                "blocked_domains": ["dailymail.co.uk"],
            })
        urls = [r["url"] for r in resp.json()["data"]]
        assert all("dailymail.co.uk" not in u for u in urls)

    def test_provider_failed_returns_5xx(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.NEWS], news_bucket=_error_bucket("searxng"))
        service = _service_with(provider)
        with patch("app.api.news.get_news_service", return_value=service):
            resp = client.post("/v1/search/news", json={"query": "test"})
        assert resp.status_code in (502, 503)

    def test_legacy_path_still_works(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.NEWS])
        service = _service_with(provider)
        with patch("app.api.news.get_news_service", return_value=service):
            resp = client.post("/v1/news", json={"query": "test"})
        assert resp.status_code == 200


# ─────────────────────────────────────── /v1/search/images ───────────────────

class TestImagesRoute:

    def test_missing_query_returns_422(self, client):
        resp = client.post("/v1/search/images", json={})
        assert resp.status_code == 422

    def test_blank_query_returns_422(self, client):
        resp = client.post("/v1/search/images", json={"query": "  "})
        assert resp.status_code == 422

    def test_success_returns_200(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.IMAGES])
        service = _service_with(provider)
        with patch("app.api.images.get_image_service", return_value=service):
            resp = client.post("/v1/search/images", json={"query": "mountains"})
        assert resp.status_code == 200

    def test_envelope_schema(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.IMAGES])
        service = _service_with(provider)
        with patch("app.api.images.get_image_service", return_value=service):
            resp = client.post("/v1/search/images", json={"query": "test"})
        body = resp.json()
        assert "request_id" in body
        assert "provider_used" in body
        assert "took_ms" in body
        assert "meta" in body
        assert "data" in body
        assert "errors" in body

    def test_meta_vertical_is_images(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.IMAGES])
        service = _service_with(provider)
        with patch("app.api.images.get_image_service", return_value=service):
            resp = client.post("/v1/search/images", json={"query": "test"})
        assert resp.json()["meta"]["vertical"] == "images"

    def test_image_result_has_image_url(self, client):
        items = [
            InternalSearchResult(
                title="Cat",
                url="https://example.com/cat-page",
                snippet="",
                provider_rank=1,
                raw={"image": "https://cdn.example.com/cat.jpg", "width": 800, "height": 600},
            )
        ]
        bucket = ProviderBucket(provider_id="searxng", items=items, elapsed_ms=10.0)
        provider = FakeProvider("searxng", verticals=[Vertical.IMAGES], images_bucket=bucket)
        service = _service_with(provider)
        with patch("app.api.images.get_image_service", return_value=service):
            resp = client.post("/v1/search/images", json={"query": "cat"})
        item = resp.json()["data"][0]
        assert "image_url" in item
        assert item["image_url"] == "https://cdn.example.com/cat.jpg"

    def test_image_result_width_height(self, client):
        items = [
            InternalSearchResult(
                title="T",
                url="https://example.com/img",
                snippet="",
                provider_rank=1,
                raw={"image": "https://cdn.example.com/img.jpg", "width": 1920, "height": 1080},
            )
        ]
        bucket = ProviderBucket(provider_id="searxng", items=items, elapsed_ms=10.0)
        provider = FakeProvider("searxng", verticals=[Vertical.IMAGES], images_bucket=bucket)
        service = _service_with(provider)
        with patch("app.api.images.get_image_service", return_value=service):
            resp = client.post("/v1/search/images", json={"query": "test"})
        item = resp.json()["data"][0]
        assert item["width"] == 1920
        assert item["height"] == 1080

    def test_image_url_falls_back_to_thumbnail(self, client):
        items = [
            InternalSearchResult(
                title="T",
                url="https://example.com/page",
                snippet="",
                provider_rank=1,
                thumbnail_url="https://thumb.example.com/t.jpg",
            )
        ]
        bucket = ProviderBucket(provider_id="searxng", items=items, elapsed_ms=5.0)
        provider = FakeProvider("searxng", verticals=[Vertical.IMAGES], images_bucket=bucket)
        service = _service_with(provider)
        with patch("app.api.images.get_image_service", return_value=service):
            resp = client.post("/v1/search/images", json={"query": "test"})
        item = resp.json()["data"][0]
        assert item["image_url"] == "https://thumb.example.com/t.jpg"

    def test_uses_images_vertical_not_web(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.IMAGES])
        called_with: list = []
        original = provider.search_images

        async def spy(req):
            called_with.append("images")
            return await original(req)

        provider.search_images = spy
        service = _service_with(provider)
        with patch("app.api.images.get_image_service", return_value=service):
            client.post("/v1/search/images", json={"query": "test"})

        assert called_with == ["images"]

    def test_blocked_domain_filtered(self, client):
        items = (
            _make_items(2, "searxng", "https://shutterstock.com")
            + _make_items(2, "searxng", "https://unsplash.com")
        )
        bucket = ProviderBucket(provider_id="searxng", items=items, elapsed_ms=10.0)
        provider = FakeProvider("searxng", verticals=[Vertical.IMAGES], images_bucket=bucket)
        service = _service_with(provider)
        with patch("app.api.images.get_image_service", return_value=service):
            resp = client.post("/v1/search/images", json={
                "query": "nature",
                "blocked_domains": ["shutterstock.com"],
            })
        urls = [r["url"] for r in resp.json()["data"]]
        assert all("shutterstock.com" not in u for u in urls)

    def test_provider_failed_returns_5xx(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.IMAGES], images_bucket=_error_bucket("searxng"))
        service = _service_with(provider)
        with patch("app.api.images.get_image_service", return_value=service):
            resp = client.post("/v1/search/images", json={"query": "test"})
        assert resp.status_code in (502, 503)

    def test_legacy_path_still_works(self, client):
        provider = FakeProvider("searxng", verticals=[Vertical.IMAGES])
        service = _service_with(provider)
        with patch("app.api.images.get_image_service", return_value=service):
            resp = client.post("/v1/images", json={"query": "test"})
        assert resp.status_code == 200


# ─────────────────────────────────────── domain filter unit tests ─────────────

class TestDomainFilter:
    """Unit tests for the domain filtering logic in isolation."""

    from app.services.domain_filter import apply_domain_filters

    def _make_result(self, url: str, rank: int = 1):
        from app.models.common import NormalizedResult
        return NormalizedResult(rank=rank, title="T", url=url, score=0.5)

    def test_no_filters_returns_all(self):
        from app.services.domain_filter import apply_domain_filters
        results = [self._make_result("https://a.com"), self._make_result("https://b.com", 2)]
        out = apply_domain_filters(results, blocked_domains=[], domain_allowlist=[])
        assert len(out) == 2

    def test_blocked_domain_removed(self):
        from app.services.domain_filter import apply_domain_filters
        results = [self._make_result("https://reddit.com/x"), self._make_result("https://python.org", 2)]
        out = apply_domain_filters(results, blocked_domains=["reddit.com"], domain_allowlist=[])
        assert len(out) == 1
        assert "python.org" in out[0].url

    def test_blocked_subdomain_also_removed(self):
        from app.services.domain_filter import apply_domain_filters
        results = [self._make_result("https://news.google.com/x"), self._make_result("https://python.org", 2)]
        out = apply_domain_filters(results, blocked_domains=["google.com"], domain_allowlist=[])
        assert len(out) == 1

    def test_allowlist_keeps_only_matching(self):
        from app.services.domain_filter import apply_domain_filters
        results = [
            self._make_result("https://arxiv.org/abs/1234", 1),
            self._make_result("https://reddit.com/r/ml", 2),
        ]
        out = apply_domain_filters(results, blocked_domains=[], domain_allowlist=["arxiv.org"])
        assert len(out) == 1
        assert "arxiv.org" in out[0].url

    def test_allowlist_includes_subdomains(self):
        from app.services.domain_filter import apply_domain_filters
        results = [self._make_result("https://docs.python.org/3/", 1)]
        out = apply_domain_filters(results, blocked_domains=[], domain_allowlist=["python.org"])
        assert len(out) == 1

    def test_ranks_rewritten_after_filter(self):
        from app.services.domain_filter import apply_domain_filters
        results = [
            self._make_result("https://blocked.com/x", 1),
            self._make_result("https://good.com/y", 2),
            self._make_result("https://good.com/z", 3),
        ]
        out = apply_domain_filters(results, blocked_domains=["blocked.com"], domain_allowlist=[])
        assert [r.rank for r in out] == [1, 2]

    def test_block_takes_precedence_over_allowlist(self):
        from app.services.domain_filter import apply_domain_filters
        results = [self._make_result("https://evil.com/page")]
        out = apply_domain_filters(
            results,
            blocked_domains=["evil.com"],
            domain_allowlist=["evil.com"],  # both block and allow — block wins
        )
        assert len(out) == 0

    def test_www_stripped_from_url(self):
        from app.services.domain_filter import apply_domain_filters
        results = [self._make_result("https://www.python.org/page")]
        out = apply_domain_filters(results, blocked_domains=["python.org"], domain_allowlist=[])
        assert len(out) == 0
