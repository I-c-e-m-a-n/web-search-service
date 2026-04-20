# ---------------------------------------------------------------------------
# services/domain_filter.py — post-rank domain allow/block filtering
#
# Applied in the service layer after ranking; never in the route layer.
#
# Rules (applied in this order):
#   1. blocked_domains: remove any result whose effective host is in the list.
#   2. domain_allowlist: if non-empty, keep only results whose effective host
#      matches one of the listed domains (exact host or subdomain match).
#
# "Effective host" = netloc lowercased, www. prefix stripped.
# An empty allowlist means "allow all" (no filtering).
# ---------------------------------------------------------------------------
from __future__ import annotations

from urllib.parse import urlparse

from app.models.common import NormalizedResult


def _effective_host(url: str) -> str:
    """Return the lowercased host with www. stripped, or empty string on failure."""
    try:
        host = urlparse(url).netloc.lower()
        return host.removeprefix("www.")
    except Exception:  # noqa: BLE001
        return ""


def _matches_domain(host: str, pattern: str) -> bool:
    """Return True if `host` equals or is a subdomain of `pattern`.

    Pattern is normalised (lowercased, www. stripped) before comparison.
    Examples:
        _matches_domain("docs.python.org", "python.org")  → True
        _matches_domain("python.org", "python.org")       → True
        _matches_domain("notpython.org", "python.org")    → False
    """
    pattern = pattern.lower().removeprefix("www.")
    return host == pattern or host.endswith(f".{pattern}")


def apply_domain_filters(
    results: list[NormalizedResult],
    *,
    blocked_domains: list[str],
    domain_allowlist: list[str],
) -> list[NormalizedResult]:
    """Filter `results` by blocked and allowed domain lists.

    Called after merge_and_rank so ranks are stable before filtering.
    Re-ranks the surviving items sequentially (rank 1, 2, 3, …).
    """
    if not blocked_domains and not domain_allowlist:
        return results

    filtered: list[NormalizedResult] = []
    for item in results:
        host = _effective_host(item.url)

        # 1. Block check — skip if matched
        if any(_matches_domain(host, bd) for bd in blocked_domains):
            continue

        # 2. Allowlist check — skip if host not in allowlist
        if domain_allowlist and not any(_matches_domain(host, al) for al in domain_allowlist):
            continue

        filtered.append(item)

    # Re-assign ranks so they are contiguous after filtering
    return [item.model_copy(update={"rank": i}) for i, item in enumerate(filtered, start=1)]
