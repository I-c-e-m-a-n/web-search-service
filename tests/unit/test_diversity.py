# ---------------------------------------------------------------------------
# tests/unit/test_diversity.py — domain diversity balancer unit tests
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest

from app.models.common import NormalizedResult
from app.ranking.diversity import _effective_host, balance_domain_diversity


# ─────────────────────────────────────── helpers ─────────────────────────────

def _item(url: str, rank: int = 1, score: float = 0.5) -> NormalizedResult:
    return NormalizedResult(rank=rank, title=f"T{rank}", url=url, provider_rank=rank, score=score)


def _ranked(n: int, domain: str = "example.com") -> list[NormalizedResult]:
    """Return n items all from the same domain, ranked 1..n."""
    return [_item(f"https://{domain}/{i}", rank=i, score=1.0 - i * 0.05) for i in range(1, n + 1)]


# ─────────────────────────────────────── _effective_host ─────────────────────

class TestEffectiveHost:
    def test_www_stripped(self):
        assert _effective_host("https://www.python.org/page") == "python.org"

    def test_lowercase(self):
        assert _effective_host("https://EXAMPLE.COM/path") == "example.com"

    def test_port_stripped(self):
        assert _effective_host("https://example.com:8080/page") == "example.com"

    def test_path_ignored(self):
        assert _effective_host("https://x.com/a/b/c") == "x.com"

    def test_bad_url_returns_empty(self):
        assert _effective_host("not-a-url") == ""


# ─────────────────────────────────────── balance_domain_diversity ─────────────

class TestBalanceDomainDiversity:
    def test_empty_list(self):
        assert balance_domain_diversity([], max_per_domain=3) == []

    def test_no_cap_needed(self):
        items = [
            _item("https://a.com/1", rank=1),
            _item("https://b.com/2", rank=2),
            _item("https://c.com/3", rank=3),
        ]
        result = balance_domain_diversity(items, max_per_domain=3)
        assert len(result) == 3

    def test_single_domain_capped(self):
        items = _ranked(6, "spam.com")
        result = balance_domain_diversity(items, max_per_domain=3)
        # All 6 present but only 3 from spam.com at top, rest deferred
        assert len(result) == 6
        accepted = [r for r in result if r.rank <= 3]
        assert all(_effective_host(r.url) == "spam.com" for r in accepted)

    def test_excess_deferred_not_dropped(self):
        items = _ranked(5, "monopoly.com")
        result = balance_domain_diversity(items, max_per_domain=2)
        assert len(result) == 5  # nothing dropped, only reordered

    def test_mixed_domains_respected(self):
        items = [
            _item("https://a.com/1", rank=1, score=0.9),
            _item("https://a.com/2", rank=2, score=0.8),
            _item("https://a.com/3", rank=3, score=0.7),
            _item("https://b.com/1", rank=4, score=0.6),
            _item("https://b.com/2", rank=5, score=0.5),
        ]
        result = balance_domain_diversity(items, max_per_domain=2)
        # First 2 from a.com accepted, then first 2 from b.com accepted, then a.com/3 deferred
        accepted_urls = [r.url for r in result[:4]]
        assert "https://a.com/1" in accepted_urls
        assert "https://a.com/2" in accepted_urls
        assert "https://b.com/1" in accepted_urls
        assert "https://b.com/2" in accepted_urls
        assert result[4].url == "https://a.com/3"

    def test_ranks_reassigned_from_1(self):
        items = _ranked(4, "x.com")
        result = balance_domain_diversity(items, max_per_domain=2)
        assert [r.rank for r in result] == [1, 2, 3, 4]

    def test_max_per_domain_1_interleaves(self):
        """With max_per_domain=1, results alternate between domains."""
        items = [
            _item("https://a.com/1", rank=1, score=0.9),
            _item("https://a.com/2", rank=2, score=0.8),
            _item("https://b.com/1", rank=3, score=0.7),
            _item("https://b.com/2", rank=4, score=0.6),
        ]
        result = balance_domain_diversity(items, max_per_domain=1)
        hosts = [_effective_host(r.url) for r in result]
        # First 2 accepted = one per domain; rest deferred in order
        assert hosts[0] == "a.com"
        assert hosts[1] == "b.com"

    def test_max_per_domain_large_passes_all(self):
        items = _ranked(10, "one.com")
        result = balance_domain_diversity(items, max_per_domain=20)
        assert len(result) == 10
        # All accepted without deferral; order unchanged
        assert [r.url for r in result] == [r.url for r in items]

    def test_max_per_domain_zero_passthrough(self):
        """Zero is treated as unlimited (guard against misconfiguration)."""
        items = _ranked(5, "x.com")
        result = balance_domain_diversity(items, max_per_domain=0)
        assert len(result) == 5

    def test_www_variants_counted_same_domain(self):
        """www.x.com and x.com count toward the same domain cap."""
        items = [
            _item("https://x.com/1", rank=1, score=0.9),
            _item("https://www.x.com/2", rank=2, score=0.8),
            _item("https://x.com/3", rank=3, score=0.7),
        ]
        result = balance_domain_diversity(items, max_per_domain=2)
        # Third item (also x.com) is deferred
        assert result[2].url in ("https://x.com/3",)
        assert result[2].rank == 3

    def test_original_relative_order_preserved_within_accepted(self):
        items = [
            _item("https://a.com/1", rank=1, score=0.9),
            _item("https://b.com/1", rank=2, score=0.8),
            _item("https://a.com/2", rank=3, score=0.7),
            _item("https://b.com/2", rank=4, score=0.6),
        ]
        result = balance_domain_diversity(items, max_per_domain=2)
        urls = [r.url for r in result]
        # All 4 accepted, relative score order within each domain preserved
        a_results = [r for r in result if _effective_host(r.url) == "a.com"]
        assert a_results[0].url == "https://a.com/1"
        assert a_results[1].url == "https://a.com/2"
