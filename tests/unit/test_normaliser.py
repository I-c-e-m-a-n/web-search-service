# ---------------------------------------------------------------------------
# tests/unit/test_normaliser.py
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest

from app.extractors.normaliser import normalise_item, _clean_text, _display_url
from app.models.search import InternalSearchResult


def _item(**kwargs) -> InternalSearchResult:
    defaults = dict(title="T", url="https://example.com/path")
    defaults.update(kwargs)
    return InternalSearchResult(**defaults)


def test_clean_text_strips_whitespace():
    assert _clean_text("  hello   world  ") == "hello world"


def test_clean_text_replaces_newlines():
    assert _clean_text("line1\nline2") == "line1 line2"


def test_clean_text_collapses_tabs():
    assert _clean_text("a\t\tb") == "a b"


def test_display_url_strips_www():
    assert _display_url("https://www.example.com/path") == "example.com/path"


def test_display_url_no_trailing_slash():
    assert not _display_url("https://example.com/").endswith("/")


def test_normalise_item_title_stripped():
    item = _item(title="  Hello World  ")
    result = normalise_item(item, rank=1)
    assert result.title == "Hello World"


def test_normalise_item_snippet_stripped():
    item = _item(snippet="   some snippet\n\n")
    result = normalise_item(item, rank=1)
    assert result.snippet == "some snippet"


def test_normalise_item_fills_display_url():
    item = _item(url="https://example.com/page", displayed_url="")
    result = normalise_item(item, rank=1)
    assert result.display_url == "example.com/page"
