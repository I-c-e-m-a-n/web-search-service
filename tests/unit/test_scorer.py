# ---------------------------------------------------------------------------
# tests/unit/test_scorer.py
# ---------------------------------------------------------------------------
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.common import NormalizedResult
from app.ranking.scorer import apply_scores, score_item, _freshness_score, _rank_score


def _item(rank: int, published_at=None) -> NormalizedResult:
    return NormalizedResult(
        rank=rank,
        title=f"Result {rank}",
        url=f"https://example.com/{rank}",
        provider_rank=rank,
        published_at=published_at,
    )


def test_rank_score_first_highest():
    assert _rank_score(1, 10) > _rank_score(5, 10) > _rank_score(10, 10)


def test_rank_score_single_item():
    assert _rank_score(1, 1) == 1.0


def test_freshness_today():
    now = datetime.now(tz=timezone.utc)
    assert _freshness_score(now) == 1.0


def test_freshness_old():
    old = datetime.now(tz=timezone.utc) - timedelta(days=400)
    assert _freshness_score(old) == 0.0


def test_freshness_unknown():
    assert _freshness_score(None) == 0.5


def test_apply_scores_sorts_descending():
    items = [_item(3), _item(1), _item(2)]
    scored = apply_scores(items)
    scores = [i.score for i in scored]
    assert scores == sorted(scores, reverse=True)


def test_apply_scores_reassigns_ranks():
    items = [_item(3), _item(1), _item(2)]
    scored = apply_scores(items)
    assert [i.rank for i in scored] == [1, 2, 3]


def test_apply_scores_empty():
    assert apply_scores([]) == []


# ─────────────────────────────────────── effective weights ───────────────────

from app.ranking.scorer import _effective_weights


class TestEffectiveWeights:
    def test_no_boost_unchanged(self):
        eff_rel, eff_fresh = _effective_weights(0.8, 0.2, 1.0)
        assert abs(eff_rel - 0.8) < 0.001
        assert abs(eff_fresh - 0.2) < 0.001

    def test_boost_increases_freshness(self):
        _, eff_fresh_base = _effective_weights(0.8, 0.2, 1.0)
        _, eff_fresh_boosted = _effective_weights(0.8, 0.2, 1.5)
        assert eff_fresh_boosted > eff_fresh_base

    def test_weights_sum_to_one(self):
        for boost in (1.0, 1.5, 2.0, 5.0):
            r, f = _effective_weights(0.8, 0.2, boost)
            assert abs(r + f - 1.0) < 1e-6, f"weights don't sum to 1 at boost={boost}"

    def test_extreme_boost_clamped(self):
        """Even a very large boost should not push freshness above 1.0 before normalization."""
        r, f = _effective_weights(0.8, 0.2, 100.0)
        assert 0.0 <= f <= 1.0
        assert 0.0 <= r <= 1.0
        assert abs(r + f - 1.0) < 1e-6


# ─────────────────────────────────────── news freshness boost ────────────────

from app.models.enums import Vertical


class TestNewsFreshnessBoost:
    def _fresh_item(self, rank: int) -> NormalizedResult:
        return NormalizedResult(
            rank=rank,
            title=f"News {rank}",
            url=f"https://news.com/{rank}",
            provider_rank=rank,
            published_at=datetime.now(tz=timezone.utc),  # published today → freshness=1.0
        )

    def _stale_item(self, rank: int) -> NormalizedResult:
        return NormalizedResult(
            rank=rank,
            title=f"Stale {rank}",
            url=f"https://old.com/{rank}",
            provider_rank=rank,
            published_at=datetime.now(tz=timezone.utc) - timedelta(days=300),  # almost a year old
        )

    def test_news_boost_raises_score_of_fresh_items(self):
        # rank=3/3 → relevance < 1.0, so boosting freshness pulls score up
        item = self._fresh_item(3)
        score_web = score_item(item, 3, weight_relevance=0.8, weight_freshness=0.2, freshness_boost=1.0)
        score_news = score_item(item, 3, weight_relevance=0.8, weight_freshness=0.2, freshness_boost=1.5)
        assert score_news > score_web

    def test_news_boost_lowers_score_of_stale_items(self):
        # rank=3/3 → relevance < 1.0; stale → freshness low; boosting freshness weight hurts stale
        item = self._stale_item(3)
        score_web = score_item(item, 3, weight_relevance=0.8, weight_freshness=0.2, freshness_boost=1.0)
        score_news = score_item(item, 3, weight_relevance=0.8, weight_freshness=0.2, freshness_boost=1.5)
        assert score_news < score_web

    def test_score_always_in_unit_range(self):
        for rank in range(1, 6):
            for boost in (1.0, 1.5, 2.0):
                item = self._fresh_item(rank)
                s = score_item(item, 5, freshness_boost=boost)
                assert 0.0 <= s <= 1.0, f"score {s} out of range at rank={rank} boost={boost}"

    def test_apply_scores_with_news_boost_reorders_fresh_first(self):
        """A fresh item ranked lower than a stale item should rise in news mode."""
        stale = NormalizedResult(
            rank=1, title="Old news", url="https://a.com", provider_rank=1,
            published_at=datetime.now(tz=timezone.utc) - timedelta(days=300), score=0.0,
        )
        fresh = NormalizedResult(
            rank=2, title="Breaking news", url="https://b.com", provider_rank=2,
            published_at=datetime.now(tz=timezone.utc), score=0.0,
        )
        scored = apply_scores([stale, fresh], weight_relevance=0.5, weight_freshness=0.5, freshness_boost=2.0)
        assert scored[0].url == "https://b.com"  # fresh item wins

    def test_provider_rank_preserved_after_scoring(self):
        """Scoring must not mutate provider_rank."""
        item = NormalizedResult(rank=2, title="T", url="https://x.com", provider_rank=7)
        scored = apply_scores([item])
        assert scored[0].provider_rank == 7
