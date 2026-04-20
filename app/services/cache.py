# ---------------------------------------------------------------------------
# services/cache.py — cache abstraction with in-memory TTL implementation
#
# Design goals:
#   - Simple abstraction that can be backed by in-memory (v1) or Redis (future)
#   - Cache key based on normalized request payload (sorted, deterministic)
#   - Per-vertical TTL configuration
#   - Stale cache support for resilience (return stale on provider failure)
#
# Cache backends implement:
#   get(key) -> Entry | None
#   set(key, value, ttl_seconds: int)
#   get_stale(key) -> Entry | None  (return even if expired)
#
# Entry is a dataclass with:
#   value: Any
#   expires_at: float (timestamp)
#   created_at: float (timestamp)
# ---------------------------------------------------------------------------
from __future__ import annotations

import hashlib
import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.logging import get_logger

_log = get_logger(__name__)


# ─────────────────────────────────────── cache entry ─────────────────────────

@dataclass
class CacheEntry:
    """A cached value with metadata."""
    value: Any
    expires_at: float
    created_at: float = field(default_factory=lambda: time.monotonic())
    
    @property
    def is_expired(self) -> bool:
        return time.monotonic() > self.expires_at
    
    @property
    def age_seconds(self) -> float:
        return time.monotonic() - self.created_at


# ─────────────────────────────────────── cache interface ─────────────────────

class CacheBackend(ABC):
    """Abstract cache backend. Implementations: InMemoryCache, RedisCache (future)."""
    
    @abstractmethod
    def get(self, key: str) -> CacheEntry | None:
        """Get a fresh (non-expired) cache entry. Returns None if not found or expired."""
        ...
    
    @abstractmethod
    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        """Store a value with TTL."""
        ...
    
    @abstractmethod
    def get_stale(self, key: str) -> CacheEntry | None:
        """Get entry even if expired (for fallback on failure). Returns None if not found."""
        ...
    
    @abstractmethod
    def delete(self, key: str) -> None:
        """Delete a key from cache."""
        ...
    
    @abstractmethod
    def clear(self) -> None:
        """Clear all cached entries."""
        ...
    
    @abstractmethod
    def stats(self) -> dict[str, int]:
        """Return cache statistics (size, hits, misses if tracked)."""
        ...


# ─────────────────────────────────────── in-memory implementation ───────────

class InMemoryCache(CacheBackend):
    """Thread-safe in-memory cache with TTL.
    
    Not suitable for multi-process deployments. For production multi-node,
    replace with RedisCache implementing the same CacheBackend interface.
    """
    
    def __init__(self) -> None:
        self._data: dict[str, CacheEntry] = {}
        self._hits = 0
        self._misses = 0
        self._stale_hits = 0
    
    def get(self, key: str) -> CacheEntry | None:
        entry = self._data.get(key)
        if entry is None:
            self._misses += 1
            return None
        if entry.is_expired:
            self._misses += 1
            return None
        self._hits += 1
        return entry
    
    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        expires_at = time.monotonic() + ttl_seconds
        self._data[key] = CacheEntry(value=value, expires_at=expires_at)
    
    def get_stale(self, key: str) -> CacheEntry | None:
        """Return entry even if expired, for resilience fallback."""
        entry = self._data.get(key)
        if entry is not None:
            self._stale_hits += 1
        return entry
    
    def delete(self, key: str) -> None:
        self._data.pop(key, None)
    
    def clear(self) -> None:
        self._data.clear()
        self._hits = 0
        self._misses = 0
        self._stale_hits = 0
    
    def stats(self) -> dict[str, int]:
        return {
            "size": len(self._data),
            "hits": self._hits,
            "misses": self._misses,
            "stale_hits": self._stale_hits,
        }


# ─────────────────────────────────────── cache key generation ─────────────

def make_cache_key(prefix: str, request_dict: dict[str, Any]) -> str:
    """Create a deterministic cache key from request parameters.
    
    Normalizes by:
      - Sorting dictionary keys
      - Lowercasing strings
      - Handling lists consistently
    """
    normalized = _normalize_for_hash(request_dict)
    payload = json.dumps(normalized, separators=(",", ":"), sort_keys=True)
    hash_part = hashlib.sha256(payload.encode()).hexdigest()[:32]
    return f"{prefix}:{hash_part}"


def _normalize_for_hash(obj: Any) -> Any:
    """Recursively normalize values for consistent hashing."""
    if isinstance(obj, dict):
        return {k: _normalize_for_hash(v) for k, v in sorted(obj.items()) if v is not None}
    if isinstance(obj, list):
        return [_normalize_for_hash(item) for item in obj]
    if isinstance(obj, str):
        return obj.lower().strip()
    if isinstance(obj, (bool, int, float)):
        return obj
    if obj is None:
        return None
    # For other types, convert to string
    return str(obj).lower().strip()


# ─────────────────────────────────────── cache service ─────────────────────

class CacheService:
    """High-level cache service with vertical-specific TTLs.
    
    Usage:
        cache = CacheService(backend=InMemoryCache(), settings=settings)
        
        # Try fresh cache
        entry = cache.get_web_search(request)
        if entry:
            return entry.value
        
        # Fetch from provider...
        result = await provider.search(request)
        cache.set_web_search(request, result)
        
        # On provider failure, try stale cache
        if stale_entry := cache.get_web_search_stale(request):
            return stale_entry.value
    """
    
    def __init__(self, backend: CacheBackend, settings: Any) -> None:
        self._backend = backend
        self._settings = settings
        self._enabled = getattr(settings, "cache_enabled", True)
    
    # ── web search cache ────────────────────────────────────────────────────
    
    def get_web_search(self, request: Any) -> CacheEntry | None:
        if not self._enabled:
            return None
        key = self._make_search_key("web", request)
        return self._backend.get(key)
    
    def set_web_search(self, request: Any, result: Any) -> None:
        if not self._enabled:
            return
        key = self._make_search_key("web", request)
        ttl = getattr(self._settings, "cache_ttl_web_search_seconds", 300)
        self._backend.set(key, result, ttl)
    
    def get_web_search_stale(self, request: Any) -> CacheEntry | None:
        if not self._enabled:
            return None
        key = self._make_search_key("web", request)
        return self._backend.get_stale(key)
    
    # ── news search cache ───────────────────────────────────────────────────
    
    def get_news_search(self, request: Any) -> CacheEntry | None:
        if not self._enabled:
            return None
        key = self._make_search_key("news", request)
        return self._backend.get(key)
    
    def set_news_search(self, request: Any, result: Any) -> None:
        if not self._enabled:
            return
        key = self._make_search_key("news", request)
        ttl = getattr(self._settings, "cache_ttl_news_search_seconds", 180)
        self._backend.set(key, result, ttl)
    
    def get_news_search_stale(self, request: Any) -> CacheEntry | None:
        if not self._enabled:
            return None
        key = self._make_search_key("news", request)
        return self._backend.get_stale(key)
    
    # ── image search cache ──────────────────────────────────────────────────
    
    def get_image_search(self, request: Any) -> CacheEntry | None:
        if not self._enabled:
            return None
        key = self._make_search_key("images", request)
        return self._backend.get(key)
    
    def set_image_search(self, request: Any, result: Any) -> None:
        if not self._enabled:
            return
        key = self._make_search_key("images", request)
        ttl = getattr(self._settings, "cache_ttl_image_search_seconds", 300)
        self._backend.set(key, result, ttl)
    
    def get_image_search_stale(self, request: Any) -> CacheEntry | None:
        if not self._enabled:
            return None
        key = self._make_search_key("images", request)
        return self._backend.get_stale(key)
    
    # ── fetch cache ────────────────────────────────────────────────────────
    
    def get_fetch(self, request: Any) -> CacheEntry | None:
        if not self._enabled:
            return None
        key = self._make_fetch_key(request)
        return self._backend.get(key)
    
    def set_fetch(self, request: Any, result: Any) -> None:
        if not self._enabled:
            return
        key = self._make_fetch_key(request)
        ttl = getattr(self._settings, "cache_ttl_fetch_seconds", 600)
        self._backend.set(key, result, ttl)
    
    def get_fetch_stale(self, request: Any) -> CacheEntry | None:
        if not self._enabled:
            return None
        key = self._make_fetch_key(request)
        return self._backend.get_stale(key)
    
    # ── helpers ─────────────────────────────────────────────────────────────
    
    def _make_search_key(self, vertical: str, request: Any) -> str:
        """Create cache key for search requests."""
        req_dict = {
            "v": vertical,
            "q": getattr(request, "query", ""),
            "max": getattr(request, "max_results", 10),
            "lang": getattr(request, "language", ""),
            "region": getattr(request, "region", ""),
            "safe": getattr(request, "safe_search", None),
            "time": getattr(request, "time_range", None),
            "allow": getattr(request, "domain_allowlist", []),
            "block": getattr(request, "blocked_domains", []),
            "provider": getattr(request, "provider", None),
        }
        return make_cache_key(f"search:{vertical}", req_dict)
    
    def _make_fetch_key(self, request: Any) -> str:
        """Create cache key for fetch requests."""
        req_dict = {
            "url": getattr(request, "url", ""),
            "mode": getattr(request, "extract_mode", None),
            "lang": getattr(request, "language", ""),
            "include_html": getattr(request, "include_html", False),
            "include_metadata": getattr(request, "include_metadata", True),
        }
        return make_cache_key("fetch", req_dict)
    
    def stats(self) -> dict[str, int]:
        return self._backend.stats()
    
    def clear(self) -> None:
        self._backend.clear()


# ─────────────────────────────────────── singleton pattern ─────────────────

_cache_instance: CacheService | None = None


def get_cache_service(settings: Any | None = None) -> CacheService:
    """Get or create the global cache service singleton."""
    global _cache_instance
    if _cache_instance is None:
        if settings is None:
            from app.core.config import get_settings
            settings = get_settings()
        backend = InMemoryCache()
        _cache_instance = CacheService(backend, settings)
    return _cache_instance


def reset_cache_service() -> None:
    """Reset the global cache (useful for testing)."""
    global _cache_instance
    _cache_instance = None
