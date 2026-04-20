# ---------------------------------------------------------------------------
# ranking/dedup.py — URL and title-based deduplication of merged result sets
#
# Canonical URL contract (mirrors extractors/normaliser._normalise_url):
#   - Scheme-agnostic key: scheme stripped
#   - Host lowercased, "www." stripped
#   - Path trailing slash stripped (except root "/")
#   - Query params sorted alphabetically
#   - Fragment stripped
#
# Near-duplicate collapse policy:
#   When two items are declared duplicates, the one with the lower
#   provider_rank (= better upstream rank) is retained and the other
#   discarded.  This preserves the most authoritative signal.
# ---------------------------------------------------------------------------
from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlparse

from app.models.common import NormalizedResult


def _canonical_url(url: str) -> str:
    """Return a scheme-agnostic canonical key for deduplication.

    Consistent with normaliser._normalise_url but scheme-stripped so that
    http://example.com/page and https://example.com/page deduplicate to the
    same key.
    """
    try:
        p = urlparse(url.strip().lower())
        host = p.netloc
        if host.startswith("www."):
            host = host[4:]
        # Strip implicit default ports
        if host.endswith(":80"):
            host = host[:-3]
        elif host.endswith(":443"):
            host = host[:-4]

        path = p.path
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
        if not path:
            path = "/"

        query = ""
        if p.query:
            pairs = parse_qsl(p.query, keep_blank_values=True)
            query = "?" + urlencode(sorted(pairs))

        return f"{host}{path}{query}"
    except Exception:  # noqa: BLE001
        return url.strip().lower()


def _token_overlap(a: str, b: str, threshold: float) -> bool:
    """Return True when the Jaccard similarity of word tokens meets the threshold."""
    ta = set(a.lower().split())
    tb = set(b.lower().split())
    if not ta or not tb:
        return False
    intersection = len(ta & tb)
    union = len(ta | tb)
    return (intersection / union) >= threshold if union else False


def deduplicate(
    items: list[NormalizedResult],
    similarity_threshold: float = 0.85,
) -> list[NormalizedResult]:
    """Remove near-duplicate results, retaining the best-ranked item per cluster.

    Input contract:
        `items` are pre-sorted by descending score (merger calls apply_scores first).
        `provider_rank` on each item carries the original upstream rank signal.

    Collapse strategy (applied in priority order):
    1. Canonical URL match (scheme-agnostic, www-stripped, params sorted).
       http:// vs https:// for the same path → same key.
    2. Title token Jaccard overlap >= similarity_threshold.

    When a duplicate is found, the retained item is the one already in the
    output list (i.e. the item that was seen first, which has the higher score
    after scoring).  The challenger is discarded.
    """
    seen_urls: set[str] = set()
    seen_titles: list[str] = []
    out: list[NormalizedResult] = []

    for item in items:
        canonical = _canonical_url(item.url)

        if canonical in seen_urls:
            continue

        is_title_dup = any(
            _token_overlap(item.title, t, similarity_threshold)
            for t in seen_titles
        )
        if is_title_dup:
            continue

        seen_urls.add(canonical)
        seen_titles.append(item.title)
        out.append(item)

    return out
