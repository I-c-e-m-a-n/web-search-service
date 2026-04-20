# ---------------------------------------------------------------------------
# services/fetcher.py — async HTTP fetch with security guards, redirect limits,
#                        content-type restrictions, and response size limits.
#
# This module is intentionally provider-agnostic and extraction-agnostic.
# It only fetches bytes and returns a FetchedPage dataclass.
# Extraction lives in services/extractor.py.
# Security validation lives in services/fetch_security.py.
#
# Guards (in order applied):
#   1. Security pre-check  — DNS resolution, IP validation (localhost, private, metadata)
#   2. Scheme guard        — only http/https accepted
#   3. Redirect limit      — enforce max_redirects via manual redirect handling
#   4. Per-request timeout — timeout_ms from request, falls back to config default
#   5. Content-type guard   — reject non-HTML responses (image/*, application/*, video/*, etc.)
#   6. Size limit          — stream body up to fetch_max_response_bytes; reject larger
#
# Errors raised:
#   FetchSecurityError    (403) — URL/IP/host blocked for security reasons
#   FetchSchemeError      (400) — unsupported URL scheme (file://, ftp://, etc.)
#   FetchRedirectError    (400) — redirect limit exceeded or redirect to blocked host
#   FetchContentTypeError (415) — response is not HTML
#   FetchSizeError        (413) — response body exceeds size limit
#   FetchTimeoutError     (504) — upstream timed out
#   FetchNetworkError     (502) — any other connectivity failure
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from dataclasses import dataclass
from http import HTTPStatus

import httpx

from app.core.logging import get_logger
from app.services.fetch_security import (
    FetchHostError,
    FetchRedirectError,
    FetchSchemeError as SecurityFetchSchemeError,
    FetchSecurityError,
    check_redirect_security,
    validate_url_security,
)

_log = get_logger(__name__)

_HTML_CONTENT_TYPE_RE = re.compile(r"\btext/html\b", re.IGNORECASE)
_XHTML_CONTENT_TYPE_RE = re.compile(r"\bapplication/xhtml\b", re.IGNORECASE)

_FETCH_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "User-Agent": (
        "Mozilla/5.0 (compatible; WebSearchService/1.0; +https://github.com/web-search-service)"
    ),
}


# ─────────────────────────────────────── result type ─────────────────────────

@dataclass
class FetchedPage:
    """Raw fetch result — HTML bytes + metadata from the HTTP response."""
    url: str                          # final URL after redirects
    requested_url: str                # original requested URL
    status_code: int
    content_type: str
    html: str                         # decoded body (UTF-8 best-effort)
    response_bytes: int               # actual body size in bytes
    elapsed_ms: float


# ─────────────────────────────────────── errors ───────────────────────────────

class FetchError(Exception):
    """Base class for all fetcher errors.  Carries an HTTP status code."""
    status_code: int = HTTPStatus.BAD_GATEWAY.value

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class FetchSchemeError(FetchError):
    """URL scheme is not supported (http/https only)."""
    status_code = HTTPStatus.BAD_REQUEST.value


class FetchSecurityError(FetchError):
    """Security violation - blocked IP, private range, metadata endpoint, etc."""
    status_code = HTTPStatus.FORBIDDEN.value


class FetchRedirectError(FetchError):
    """Redirect limit exceeded or redirect to blocked host."""
    status_code = HTTPStatus.BAD_REQUEST.value


class FetchContentTypeError(FetchError):
    """Response Content-Type is not acceptable (must be HTML/XHTML)."""
    status_code = HTTPStatus.UNSUPPORTED_MEDIA_TYPE.value


class FetchSizeError(FetchError):
    """Response body exceeds configured size limit."""
    status_code = HTTPStatus.REQUEST_ENTITY_TOO_LARGE.value


class FetchTimeoutError(FetchError):
    """Request timed out."""
    status_code = HTTPStatus.GATEWAY_TIMEOUT.value


class FetchNetworkError(FetchError):
    """Network-level failure (connection refused, DNS failure after validation, etc.)."""
    status_code = HTTPStatus.BAD_GATEWAY.value


# ─────────────────────────────────────── fetch ────────────────────────────────

def _is_html_content_type(content_type: str) -> bool:
    return bool(
        _HTML_CONTENT_TYPE_RE.search(content_type)
        or _XHTML_CONTENT_TYPE_RE.search(content_type)
    )


async def fetch_url(
    url: str,
    *,
    client: httpx.AsyncClient,
    timeout_s: float,
    max_bytes: int,
    max_redirects: int = 5,
) -> FetchedPage:
    """Fetch `url` and return a `FetchedPage`.

    Performs security validation (DNS/IP checks) before each request, including
    redirect targets. Enforces redirect limits and blocks unsafe redirects.

    Args:
        url:           The URL to fetch (must be http or https).
        client:        Shared httpx AsyncClient (injected by caller).
        timeout_s:     Per-request timeout in seconds.
        max_bytes:     Maximum response body size; raises FetchSizeError if exceeded.
        max_redirects: Maximum number of redirects to follow (default: 5).

    Raises:
        FetchSchemeError       — scheme is not http/https or blocked (file://, ftp://).
        FetchSecurityError     — host/IP blocked (localhost, private, metadata, etc.).
        FetchRedirectError     — redirect limit exceeded or redirect to blocked host.
        FetchTimeoutError      — upstream timed out.
        FetchNetworkError      — any other connectivity failure.
        FetchContentTypeError  — response Content-Type is not HTML/XHTML.
        FetchSizeError         — response body exceeds max_bytes.
    """
    import time

    requested_url = url
    current_url = url
    redirect_count = 0
    resolved_ip: str | None = None

    _log.debug(
        "fetch.start",
        extra={"url": url, "timeout_s": timeout_s, "max_bytes": max_bytes, "max_redirects": max_redirects},
    )

    t0 = time.perf_counter()

    while True:
        # 1. Security pre-check: validate URL scheme, resolve DNS, check IPs
        try:
            _, resolved_ip = validate_url_security(current_url)
        except SecurityFetchSchemeError as exc:
            # Convert security module's scheme error to fetcher's scheme error
            raise FetchSchemeError(str(exc)) from exc
        except FetchHostError as exc:
            raise FetchSecurityError(str(exc)) from exc

        _log.debug("fetch.security_check_passed", extra={"url": current_url, "resolved_ip": resolved_ip})

        try:
            # Use streaming so we can abort early on size limit
            # Disable automatic redirects - we handle them manually for security
            async with client.stream(
                "GET",
                current_url,
                headers=_FETCH_HEADERS,
                timeout=httpx.Timeout(timeout_s),
                follow_redirects=False,
            ) as response:
                status_code = response.status_code

                # Handle redirects manually with security validation
                if 300 <= status_code < 400:
                    redirect_count += 1

                    # Get redirect target
                    location = response.headers.get("location")
                    if not location:
                        raise FetchRedirectError(f"Redirect response {status_code} has no Location header")

                    # Resolve relative URLs
                    from urllib.parse import urljoin
                    next_url = urljoin(current_url, location)

                    # Check redirect limit and target security
                    try:
                        check_redirect_security(redirect_count, max_redirects, next_url)
                    except FetchRedirectError:
                        raise
                    except FetchSecurityError as exc:
                        raise FetchRedirectError(f"Redirect to blocked URL: {exc.message}") from exc

                    _log.debug(
                        "fetch.redirect",
                        extra={
                            "from": current_url,
                            "to": next_url,
                            "count": redirect_count,
                            "status": status_code,
                        },
                    )
                    current_url = next_url
                    continue  # Follow the redirect

                # Not a redirect - process the final response
                final_url = str(response.url) if response.url else current_url
                content_type = response.headers.get("content-type", "")

                # Content-type guard — check before consuming body
                if not _is_html_content_type(content_type):
                    raise FetchContentTypeError(
                        f"Response Content-Type '{content_type}' is not HTML. "
                        f"Only text/html and application/xhtml+xml are supported."
                    )

                # Size limit — stream body with running byte counter
                chunks: list[bytes] = []
                total_bytes = 0
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise FetchSizeError(
                            f"Response body exceeds size limit of {max_bytes:,} bytes for {current_url}."
                        )
                    chunks.append(chunk)

                # Success - break out of the loop
                break

        except httpx.TimeoutException as exc:
            raise FetchTimeoutError(f"Timeout fetching {current_url}: {exc}") from exc
        except httpx.RequestError as exc:
            raise FetchNetworkError(f"Network error fetching {current_url}: {exc}") from exc
        except (FetchContentTypeError, FetchSizeError, FetchRedirectError, FetchSecurityError, FetchSchemeError):
            raise  # already typed correctly

    raw_bytes = b"".join(chunks)
    # Best-effort decode: try charset from Content-Type, then utf-8, then latin-1
    encoding = _parse_charset(content_type) or "utf-8"
    try:
        html = raw_bytes.decode(encoding, errors="replace")
    except (LookupError, UnicodeDecodeError):
        html = raw_bytes.decode("utf-8", errors="replace")

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    _log.debug(
        "fetch.done",
        extra={
            "url": final_url,
            "requested_url": requested_url,
            "status_code": status_code,
            "bytes": total_bytes,
            "elapsed_ms": elapsed_ms,
            "redirects": redirect_count,
            "resolved_ip": resolved_ip,
        },
    )

    return FetchedPage(
        url=final_url,
        requested_url=requested_url,
        status_code=status_code,
        content_type=content_type,
        html=html,
        response_bytes=total_bytes,
        elapsed_ms=elapsed_ms,
    )


# ─────────────────────────────────────── helpers ─────────────────────────────

_CHARSET_RE = re.compile(r"charset\s*=\s*([^\s;\"']+)", re.IGNORECASE)


def _parse_charset(content_type: str) -> str | None:
    """Extract charset from Content-Type header, e.g. 'text/html; charset=utf-8'."""
    m = _CHARSET_RE.search(content_type)
    return m.group(1).strip() if m else None
