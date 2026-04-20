# ---------------------------------------------------------------------------
# ranking/diversity.py — domain diversity balancing for ranked result sets
#
# Applied as a post-scoring pass inside merge_and_rank when
# ranking_diversity_enabled=True.
#
# Algorithm:
#   Walk the score-sorted list in order.  For each item, track how many
#   results from that item's effective host have already been accepted.
#   If the count is below max_per_domain, accept the item; otherwise defer it.
#   After one full pass, append all deferred items in their original order so
#   that no result is permanently lost — only repositioned.
#
# "Effective host" = netloc lowercased, www. stripped, no port.
#   (mirrors domain_filter._effective_host)
#
# This pass is deterministic: given the same scored input it always produces
# the same output.  Ranks are reassigned after the pass.
# ---------------------------------------------------------------------------
from __future__ import annotations

from urllib.parse import urlparse

from app.models.common import NormalizedResult


def _effective_host(url: str) -> str:
    """Return the deduplication host key: lowercased netloc, www. stripped, no port."""
    try:
        netloc = urlparse(url).netloc.lower()
        # Strip port
        netloc = netloc.split(":")[0]
        return netloc.removeprefix("www.")
    except Exception:  # noqa: BLE001
        return ""


def balance_domain_diversity(
    items: list[NormalizedResult],
    max_per_domain: int,
) -> list[NormalizedResult]:
    """Reorder `items` so no single domain dominates the top results.

    Items beyond `max_per_domain` for a given host are deferred to the end of
    the list in their original relative order.  Ranks are reassigned from 1.

    Args:
        items:           Score-sorted results (descending score).
        max_per_domain:  Maximum number of results to accept consecutively from
                         the same effective host before deferring the rest.

    Returns:
        Reordered list with contiguous ranks starting at 1.
    """
    if max_per_domain <= 0:
        return items

    domain_counts: dict[str, int] = {}
    accepted: list[NormalizedResult] = []
    deferred: list[NormalizedResult] = []

    for item in items:
        host = _effective_host(item.url)
        count = domain_counts.get(host, 0)
        if count < max_per_domain:
            domain_counts[host] = count + 1
            accepted.append(item)
        else:
            deferred.append(item)

    combined = accepted + deferred
    return [item.model_copy(update={"rank": i}) for i, item in enumerate(combined, start=1)]
