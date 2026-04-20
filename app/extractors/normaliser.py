# ---------------------------------------------------------------------------
# extractors/normaliser.py — converts InternalSearchResult → NormalizedResult
#
# This is the boundary between provider-internal representation and the
# public API model.  No provider-specific field names cross this boundary.
#
# URL canonicalization contract:
#   - Scheme lowercased; non-http(s) schemes returned as-is
#   - Host lowercased; leading "www." stripped
#   - Path: trailing slash removed unless path is "/" (root)
#   - Query parameters sorted alphabetically for stable dedup keys
#   - Fragment always stripped (anchors are not part of the canonical resource)
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from urllib.parse import ParseResult, parse_qsl, urlencode, urlparse, urlunparse

from app.models.common import NormalizedResult
from app.models.search import InternalSearchResult

_MULTI_SPACE_RE = re.compile(r"\s{2,}")
_HTTP_SCHEMES = frozenset(("http", "https"))


def _clean_text(text: str) -> str:
    """Strip excess whitespace and control characters."""
    text = text.replace("\n", " ").replace("\r", " ").replace("\t", " ")
    return _MULTI_SPACE_RE.sub(" ", text).strip()


def _normalise_url(url: str) -> str:
    """Return the canonical form of a URL.

    Canonical rules (applied in order):
    1. Strip surrounding whitespace.
    2. Parse; return original on failure.
    3. Only normalize http/https; return others unchanged.
    4. Lowercase scheme and host.
    5. Strip leading "www." from host.
    6. Remove trailing slash from path (keep "/" for root).
    7. Sort query parameters alphabetically.
    8. Remove fragment.
    """
    url = url.strip()
    if not url:
        return url
    try:
        p: ParseResult = urlparse(url)
        if p.scheme.lower() not in _HTTP_SCHEMES:
            return url  # e.g. data:, javascript:, mailto: — leave untouched

        scheme = p.scheme.lower()
        host = p.netloc.lower()
        # Strip port 80 for http and 443 for https (implicit defaults)
        if host.endswith(":80") and scheme == "http":
            host = host[:-3]
        elif host.endswith(":443") and scheme == "https":
            host = host[:-4]
        # Strip www.
        if host.startswith("www."):
            host = host[4:]

        path = p.path
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
        if not path:
            path = "/"

        # Sort query params for stable comparison
        query = ""
        if p.query:
            pairs = parse_qsl(p.query, keep_blank_values=True)
            query = urlencode(sorted(pairs))

        return urlunparse((scheme, host, path, p.params, query, ""))
    except Exception:  # noqa: BLE001
        return url


def _display_url(url: str) -> str:
    """Return a short human-readable URL (host + path, no scheme/params)."""
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lstrip("www.")
        path = parsed.path.rstrip("/")
        return f"{host}{path}" if path else host
    except Exception:  # noqa: BLE001
        return url


def normalise_item(item: InternalSearchResult, rank: int) -> NormalizedResult:
    """Convert one InternalSearchResult to a NormalizedResult at the given rank."""
    url = _normalise_url(item.url)
    return NormalizedResult(
        rank=rank,
        title=_clean_text(item.title),
        url=url,
        display_url=item.displayed_url or _display_url(url),
        snippet=_clean_text(item.snippet),
        source=item.source,
        published_at=item.published_at,
        language=item.language,
        thumbnail_url=item.thumbnail_url,
        provider_rank=item.provider_rank,
        # score populated later by the scorer
        score=0.0,
    )


def normalise_items(items: list[InternalSearchResult]) -> list[NormalizedResult]:
    """Normalise a flat list, assigning temporary rank by list order."""
    return [normalise_item(item, rank=pos) for pos, item in enumerate(items, start=1)]
