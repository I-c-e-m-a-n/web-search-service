# ---------------------------------------------------------------------------
# ranking/scorer.py — relevance + freshness scoring on NormalizedResult items
#
# Vertical-aware scoring:
#   For the NEWS vertical, freshness weight is amplified by a caller-supplied
#   boost factor.  The effective weights are renormalized so they always sum
#   to 1.0, keeping scores in the [0, 1] range.
#
#   effective_freshness = min(weight_freshness * boost, 1.0)
#   effective_relevance = 1.0 - effective_freshness
#
# For all other verticals (WEB, IMAGES) the boost is 1.0 (no change).
# ---------------------------------------------------------------------------
from __future__ import annotations

from datetime import datetime, timezone

from app.models.common import NormalizedResult
from app.models.enums import Vertical


def _freshness_score(published_at: datetime | None) -> float:
    """Return a [0, 1] freshness score; 1.0 = published today, 0.0 = >1 year ago."""
    if published_at is None:
        return 0.5  # neutral when date is unknown

    now = datetime.now(tz=timezone.utc)
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=timezone.utc)

    age_days = (now - published_at).days
    if age_days <= 0:
        return 1.0
    if age_days >= 365:
        return 0.0
    return 1.0 - (age_days / 365.0)


def _rank_score(rank: int, total: int) -> float:
    """Return a [0, 1] score based on current rank.  Rank 1 = 1.0."""
    if total <= 1:
        return 1.0
    return 1.0 - ((rank - 1) / total)


def _effective_weights(
    weight_relevance: float,
    weight_freshness: float,
    freshness_boost: float,
) -> tuple[float, float]:
    """Compute effective (relevance, freshness) weights after applying boost.

    The boost multiplies the freshness weight, then both weights are
    renormalized to sum to 1.0.  This keeps composite scores in [0, 1].
    """
    boosted = min(weight_freshness * freshness_boost, 1.0)
    total = weight_relevance + boosted
    if total <= 0:
        return 1.0, 0.0
    return round(weight_relevance / total, 6), round(boosted / total, 6)


def score_item(
    item: NormalizedResult,
    total_items: int,
    weight_relevance: float = 0.8,
    weight_freshness: float = 0.2,
    freshness_boost: float = 1.0,
) -> float:
    """Compute a composite [0, 1] score for a single NormalizedResult.

    Args:
        item:              The result to score.
        total_items:       Total items in the batch (used to normalise rank).
        weight_relevance:  Base relevance weight (config: ranking_score_weights_relevance).
        weight_freshness:  Base freshness weight (config: ranking_score_weights_freshness).
        freshness_boost:   Multiplier applied to freshness weight before renormalization.
                           Use ranking_news_freshness_weight_boost for NEWS vertical;
                           1.0 (no boost) for WEB / IMAGES.
    """
    eff_rel, eff_fresh = _effective_weights(weight_relevance, weight_freshness, freshness_boost)
    relevance = _rank_score(item.rank, total_items)
    freshness = _freshness_score(item.published_at)
    return round(eff_rel * relevance + eff_fresh * freshness, 4)


def apply_scores(
    items: list[NormalizedResult],
    weight_relevance: float = 0.8,
    weight_freshness: float = 0.2,
    freshness_boost: float = 1.0,
    vertical: Vertical = Vertical.WEB,
) -> list[NormalizedResult]:
    """Return items with `.score` populated, sorted descending by score, ranks reassigned.

    The `vertical` parameter is accepted for symmetry with callers but the
    boost is expected to be pre-computed by `merger.merge_and_rank` from config,
    so `freshness_boost` is the effective scalar here.
    """
    total = len(items)
    scored = [
        item.model_copy(update={
            "score": score_item(
                item, total,
                weight_relevance=weight_relevance,
                weight_freshness=weight_freshness,
                freshness_boost=freshness_boost,
            )
        })
        for item in items
    ]
    scored.sort(key=lambda i: i.score, reverse=True)
    return [
        item.model_copy(update={"rank": rank})
        for rank, item in enumerate(scored, start=1)
    ]
