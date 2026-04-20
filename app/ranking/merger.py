# ---------------------------------------------------------------------------
# ranking/merger.py — merge + rank results from multiple providers
#
# Pipeline (in order):
#   1. Collect InternalSearchResult items from successful provider buckets.
#   2. Normalise → NormalizedResult (URL canonicalization, text cleaning).
#   3. Score (rank signal + freshness; freshness boosted for NEWS vertical).
#   4. Deduplicate (URL-canonical + title Jaccard; retains highest-scored item).
#   5. Domain diversity balancing (optional; repositions overrepresented hosts).
#   6. Truncate to max_results.
#
# Ordering rationale:
#   Scoring before dedup ensures the retained item in each duplicate cluster
#   is always the highest-scored one (not just the first by provider order).
#   Diversity runs last so it reorders already-deduplicated, scored results.
# ---------------------------------------------------------------------------
from __future__ import annotations

from app.core.config import Settings
from app.extractors.normaliser import normalise_items
from app.models.common import NormalizedResult
from app.models.enums import Vertical
from app.models.search import ProviderBucket
from app.ranking.dedup import deduplicate
from app.ranking.diversity import balance_domain_diversity
from app.ranking.scorer import apply_scores


def merge_and_rank(
    provider_results: list[ProviderBucket],
    settings: Settings,
    max_results: int,
    vertical: Vertical = Vertical.WEB,
) -> list[NormalizedResult]:
    """Merge provider buckets into a single ranked, deduplicated NormalizedResult list.

    Args:
        provider_results: One bucket per provider attempt (only successful ones used).
        settings:         Runtime config (ranking weights, dedup threshold, diversity).
        max_results:      Maximum number of items to return.
        vertical:         Search vertical — used to select freshness boost for NEWS.

    Pipeline:
        normalise → score → dedup → diversity → truncate
    """
    all_items = []
    for pr in provider_results:
        if pr.error is None:
            all_items.extend(pr.items)

    if not all_items:
        return []

    # 1. Normalize
    normalised: list[NormalizedResult] = normalise_items(all_items)

    # 2. Score (vertical-aware freshness boost for NEWS)
    freshness_boost = (
        settings.ranking_news_freshness_weight_boost
        if vertical is Vertical.NEWS
        else 1.0
    )
    scored = apply_scores(
        normalised,
        weight_relevance=settings.ranking_score_weights_relevance,
        weight_freshness=settings.ranking_score_weights_freshness,
        freshness_boost=freshness_boost,
        vertical=vertical,
    )

    # 3. Deduplicate — runs on score-sorted list so highest-scored dup wins
    if settings.ranking_dedup_enabled:
        scored = deduplicate(scored, settings.ranking_dedup_similarity_threshold)

    # 4. Domain diversity balancing
    if settings.ranking_diversity_enabled:
        scored = balance_domain_diversity(scored, settings.ranking_diversity_max_per_domain)

    # 5. Truncate
    return scored[:max_results]
