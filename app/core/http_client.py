# ---------------------------------------------------------------------------
# core/http_client.py — shared async httpx client lifecycle
# ---------------------------------------------------------------------------
from __future__ import annotations

import httpx

from app.core.config import Settings

_client: httpx.AsyncClient | None = None


def build_client(settings: Settings) -> httpx.AsyncClient:
    """Create a configured AsyncClient.  Called once at app startup."""
    limits = httpx.Limits(
        max_connections=settings.http_max_connections,
        max_keepalive_connections=settings.http_max_keepalive,
    )
    timeout = httpx.Timeout(
        connect=settings.http_timeout_connect_s,
        read=settings.http_timeout_read_s,
        write=settings.http_timeout_connect_s,
        pool=settings.http_timeout_total_s,
    )
    return httpx.AsyncClient(limits=limits, timeout=timeout, follow_redirects=True)


def get_http_client() -> httpx.AsyncClient:
    """Return the app-wide shared client.  Must be initialised before use."""
    if _client is None:
        raise RuntimeError("HTTP client has not been initialised.  Call init_http_client() first.")
    return _client


async def init_http_client(settings: Settings) -> None:
    global _client
    _client = build_client(settings)


async def close_http_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
