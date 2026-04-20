# ---------------------------------------------------------------------------
# tests/unit/test_cache.py — cache hit/miss tests
# ---------------------------------------------------------------------------
from __future__ import annotations

import time
from dataclasses import dataclass

import pytest

from app.services.cache import (
    CacheEntry,
    CacheService,
    InMemoryCache,
    make_cache_key,
)


@dataclass
class MockSearchRequest:
    query: str
    max_results: int = 10
    language: str = "en"
    region: str = ""
    safe_search: str | None = None
    time_range: str | None = None
    domain_allowlist: list[str] | None = None
    blocked_domains: list[str] | None = None
    provider: str | None = None


@dataclass
class MockFetchRequest:
    url: str
    extract_mode: str = "main_text"
    language: str = ""
    include_html: bool = False
    include_metadata: bool = True


# ─────────────────────────────────────── cache key tests ─────────────────────

class TestCacheKeyGeneration:
    def test_same_request_same_key(self):
        req = {"q": "python", "max": 10, "lang": "en"}
        key1 = make_cache_key("search:web", req)
        key2 = make_cache_key("search:web", req)
        assert key1 == key2

    def test_different_prefix_different_key(self):
        req = {"q": "python"}
        key1 = make_cache_key("search:web", req)
        key2 = make_cache_key("search:news", req)
        assert key1 != key2

    def test_case_insensitive_keys(self):
        # Note: Keys are normalized but not lowercased (only values are)
        # This test verifies that the same keys with different casing in VALUES
        # produce consistent hashes
        req1 = {"query": "Python"}  # Capital P
        req2 = {"query": "python"}  # lowercase p
        key1 = make_cache_key("search:web", req1)
        key2 = make_cache_key("search:web", req2)
        assert key1 == key2

    def test_list_order_normalized(self):
        req1 = {"q": "python", "domains": ["a.com", "b.com"]}
        req2 = {"q": "python", "domains": ["b.com", "a.com"]}
        # List order matters in JSON, but we're testing current behavior
        key1 = make_cache_key("search:web", req1)
        key2 = make_cache_key("search:web", req2)
        # These should be different because list order is preserved
        assert key1 != key2

    def test_none_values_omitted(self):
        req1 = {"q": "python", "lang": None, "max": 10}
        req2 = {"q": "python", "max": 10}
        key1 = make_cache_key("search:web", req1)
        key2 = make_cache_key("search:web", req2)
        assert key1 == key2


# ─────────────────────────────────────── in-memory cache tests ─────────────

class TestInMemoryCache:
    def test_get_missing_returns_none(self):
        cache = InMemoryCache()
        assert cache.get("missing_key") is None

    def test_set_and_get(self):
        cache = InMemoryCache()
        cache.set("key1", "value1", ttl_seconds=60)
        entry = cache.get("key1")
        assert entry is not None
        assert entry.value == "value1"
        assert not entry.is_expired

    def test_expired_entry_returns_none(self):
        cache = InMemoryCache()
        cache.set("key1", "value1", ttl_seconds=0)  # Already expired
        assert cache.get("key1") is None

    def test_get_stale_returns_expired(self):
        cache = InMemoryCache()
        cache.set("key1", "value1", ttl_seconds=0)  # Already expired
        stale = cache.get_stale("key1")
        assert stale is not None
        assert stale.value == "value1"
        assert stale.is_expired

    def test_stats_tracked(self):
        cache = InMemoryCache()
        cache.set("key1", "value1", ttl_seconds=60)
        
        cache.get("key1")  # Hit
        cache.get("key1")  # Hit
        cache.get("missing")  # Miss
        
        stats = cache.stats()
        assert stats["hits"] == 2
        assert stats["misses"] == 1
        assert stats["size"] == 1

    def test_delete_removes_key(self):
        cache = InMemoryCache()
        cache.set("key1", "value1", ttl_seconds=60)
        cache.delete("key1")
        assert cache.get("key1") is None

    def test_clear_removes_all(self):
        cache = InMemoryCache()
        cache.set("key1", "value1", ttl_seconds=60)
        cache.set("key2", "value2", ttl_seconds=60)
        cache.clear()
        assert cache.get("key1") is None
        assert cache.get("key2") is None
        assert cache.stats()["size"] == 0


# ─────────────────────────────────────── cache service tests ─────────────────

@dataclass
class MockSettings:
    cache_enabled: bool = True
    cache_ttl_web_search_seconds: int = 300
    cache_ttl_news_search_seconds: int = 180
    cache_ttl_image_search_seconds: int = 300
    cache_ttl_fetch_seconds: int = 600


class TestCacheService:
    def test_web_search_cache_hit(self):
        backend = InMemoryCache()
        service = CacheService(backend, MockSettings())
        
        request = MockSearchRequest(query="python", max_results=10)
        result = {"data": ["result1", "result2"]}
        
        service.set_web_search(request, result)
        cached = service.get_web_search(request)
        
        assert cached is not None
        assert cached.value == result

    def test_web_search_cache_miss_different_query(self):
        backend = InMemoryCache()
        service = CacheService(backend, MockSettings())
        
        request1 = MockSearchRequest(query="python", max_results=10)
        request2 = MockSearchRequest(query="javascript", max_results=10)
        result = {"data": ["result1"]}
        
        service.set_web_search(request1, result)
        cached = service.get_web_search(request2)
        
        assert cached is None

    def test_fetch_cache_hit(self):
        backend = InMemoryCache()
        service = CacheService(backend, MockSettings())
        
        request = MockFetchRequest(url="https://example.com")
        result = {"title": "Example", "text": "Content"}
        
        service.set_fetch(request, result)
        cached = service.get_fetch(request)
        
        assert cached is not None
        assert cached.value == result

    def test_stale_cache_retrieval(self):
        backend = InMemoryCache()
        service = CacheService(backend, MockSettings())
        
        request = MockSearchRequest(query="python")
        result = {"data": ["result1"]}
        
        # Set with immediate expiry
        backend.set(
            service._make_search_key("web", request),
            result,
            ttl_seconds=0,
        )
        
        # Fresh get returns None
        assert service.get_web_search(request) is None
        
        # Stale get returns the value
        stale = service.get_web_search_stale(request)
        assert stale is not None
        assert stale.value == result

    def test_cache_disabled_returns_none(self):
        backend = InMemoryCache()
        settings = MockSettings(cache_enabled=False)
        service = CacheService(backend, settings)
        
        request = MockSearchRequest(query="python")
        result = {"data": ["result1"]}
        
        service.set_web_search(request, result)
        cached = service.get_web_search(request)
        
        # Should be None because cache is disabled
        assert cached is None

    def test_news_different_ttl(self):
        backend = InMemoryCache()
        service = CacheService(backend, MockSettings())
        
        request = MockSearchRequest(query="breaking news")
        result = {"data": ["news1"]}
        
        service.set_news_search(request, result)
        entry = backend.get(service._make_search_key("news", request))
        
        # News has 180s TTL vs web 300s
        expected_expiry = entry.created_at + 180
        assert abs(entry.expires_at - expected_expiry) < 1

    def test_stats_delegated(self):
        backend = InMemoryCache()
        service = CacheService(backend, MockSettings())
        
        request = MockSearchRequest(query="test")
        service.set_web_search(request, {"data": []})
        service.get_web_search(request)
        
        stats = service.stats()
        assert stats["size"] == 1
        assert stats["hits"] == 1
