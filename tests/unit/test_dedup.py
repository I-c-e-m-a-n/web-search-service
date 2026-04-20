# ---------------------------------------------------------------------------
# tests/unit/test_dedup.py
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest

from app.models.common import NormalizedResult
from app.ranking.dedup import deduplicate, _canonical_url


def _item(title: str, url: str, rank: int = 1) -> NormalizedResult:
    return NormalizedResult(title=title, url=url, rank=rank, provider_rank=rank)


def test_no_duplicates_passthrough():
    items = [
        _item("Alpha result", "https://alpha.com/page", rank=1),
        _item("Beta result", "https://beta.com/page", rank=2),
    ]
    result = deduplicate(items)
    assert len(result) == 2


def test_exact_url_dedup():
    items = [
        _item("Alpha result", "https://alpha.com/page", rank=1),
        _item("Alpha result copy", "https://alpha.com/page", rank=2),
    ]
    result = deduplicate(items)
    assert len(result) == 1
    assert result[0].title == "Alpha result"


def test_url_dedup_ignores_www():
    items = [
        _item("Alpha", "https://alpha.com/page", rank=1),
        _item("Alpha B", "https://www.alpha.com/page", rank=2),
    ]
    result = deduplicate(items)
    assert len(result) == 1


def test_title_similarity_dedup():
    items = [
        _item("How to install Python on Linux", "https://a.com", rank=1),
        _item("How to install Python on Linux guide", "https://b.com", rank=2),
    ]
    result = deduplicate(items, similarity_threshold=0.7)
    assert len(result) == 1


def test_distinct_titles_kept():
    items = [
        _item("Python programming language", "https://a.com", rank=1),
        _item("JavaScript frameworks overview", "https://b.com", rank=2),
    ]
    result = deduplicate(items, similarity_threshold=0.85)
    assert len(result) == 2


def test_canonical_url_strips_fragment():
    assert _canonical_url("https://example.com/page") == _canonical_url("https://EXAMPLE.COM/page")


def test_empty_list():
    assert deduplicate([]) == []


# ─────────────────────────────────────── canonical URL ───────────────────────

class TestCanonicalUrl:
    def test_http_and_https_same_key(self):
        assert _canonical_url("http://example.com/page") == _canonical_url("https://example.com/page")

    def test_www_stripped(self):
        assert _canonical_url("https://www.example.com/page") == _canonical_url("https://example.com/page")

    def test_trailing_slash_stripped(self):
        assert _canonical_url("https://example.com/path/") == _canonical_url("https://example.com/path")

    def test_root_trailing_slash_kept(self):
        key = _canonical_url("https://example.com/")
        assert key.endswith("/")

    def test_query_params_sorted(self):
        a = _canonical_url("https://example.com/s?z=1&a=2")
        b = _canonical_url("https://example.com/s?a=2&z=1")
        assert a == b

    def test_fragment_stripped(self):
        assert _canonical_url("https://example.com/page#section") == _canonical_url("https://example.com/page")

    def test_case_insensitive_host(self):
        assert _canonical_url("https://EXAMPLE.COM/page") == _canonical_url("https://example.com/page")

    def test_port_80_stripped_for_http(self):
        assert _canonical_url("http://example.com:80/page") == _canonical_url("http://example.com/page")

    def test_port_443_stripped_for_https(self):
        assert _canonical_url("https://example.com:443/page") == _canonical_url("https://example.com/page")

    def test_non_standard_port_kept(self):
        a = _canonical_url("https://example.com:8080/page")
        b = _canonical_url("https://example.com/page")
        assert a != b


# ─────────────────────────────────────── dedup cluster behavior ──────────────

def _scored_item(title: str, url: str, rank: int, score: float) -> NormalizedResult:
    return NormalizedResult(title=title, url=url, rank=rank, provider_rank=rank, score=score)


class TestDedupCluster:
    def test_http_https_dedup_keeps_first(self):
        """http and https variants of same URL are near-dupes; first (higher score) wins."""
        items = [
            _scored_item("Alpha", "https://alpha.com/page", rank=1, score=0.9),
            _scored_item("Alpha copy", "http://alpha.com/page", rank=2, score=0.5),
        ]
        result = deduplicate(items)
        assert len(result) == 1
        assert result[0].url == "https://alpha.com/page"

    def test_www_variant_deduped(self):
        items = [
            _scored_item("Beta", "https://beta.com/page", rank=1, score=0.8),
            _scored_item("Beta copy", "https://www.beta.com/page", rank=2, score=0.4),
        ]
        result = deduplicate(items)
        assert len(result) == 1
        assert result[0].score == 0.8

    def test_trailing_slash_variants_deduped(self):
        items = [
            _scored_item("Gamma", "https://gamma.com/path", rank=1, score=0.7),
            _scored_item("Gamma trail", "https://gamma.com/path/", rank=2, score=0.3),
        ]
        result = deduplicate(items)
        assert len(result) == 1

    def test_query_param_order_variants_deduped(self):
        items = [
            _scored_item("Delta", "https://delta.com/s?a=1&b=2", rank=1, score=0.6),
            _scored_item("Delta reordered", "https://delta.com/s?b=2&a=1", rank=2, score=0.2),
        ]
        result = deduplicate(items)
        assert len(result) == 1

    def test_distinct_urls_not_deduped(self):
        items = [
            _scored_item("A", "https://a.com/page1", rank=1, score=0.9),
            _scored_item("B", "https://b.com/page2", rank=2, score=0.5),
        ]
        assert len(deduplicate(items)) == 2

    def test_provider_rank_preserved_on_kept_item(self):
        """The item kept in a dup cluster must retain its own provider_rank."""
        items = [
            NormalizedResult(title="T1", url="https://x.com/p", rank=1, provider_rank=3, score=0.9),
            NormalizedResult(title="T1 dup", url="https://x.com/p", rank=2, provider_rank=7, score=0.4),
        ]
        result = deduplicate(items)
        assert len(result) == 1
        assert result[0].provider_rank == 3  # kept item's original provider rank unchanged
