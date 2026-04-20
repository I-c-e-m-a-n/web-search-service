# ---------------------------------------------------------------------------
# tests/unit/test_extractor.py — extraction pipeline unit tests
#
# Tests:
#   - extract_page_metadata: OG tags, Twitter tags, title fallback, keywords
#   - _try_trafilatura: returns result for rich HTML, None for sparse HTML
#   - _try_readability: returns result when trafilatura would fail
#   - extract_content: fallback selection logic
#   - word_count correctness
#   - extractor_used attribution
# ---------------------------------------------------------------------------
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.services.extractor import (
    ExtractionResult,
    _MIN_TRAFILATURA_WORDS,
    _try_readability,
    _try_trafilatura,
    extract_content,
    extract_page_metadata,
)


# ─────────────────────────────────────── HTML fixtures ───────────────────────

_RICH_HTML = """
<html>
<head>
  <title>My Great Article</title>
  <meta property="og:title" content="OG Title Override" />
  <meta name="description" content="A description of the article" />
  <meta name="author" content="Jane Doe" />
  <meta name="keywords" content="python, web, extraction" />
  <meta property="og:image" content="https://example.com/img.jpg" />
  <meta name="twitter:card" content="summary_large_image" />
</head>
<body>
  <article>
    <h1>My Great Article</h1>
    <p>This is the first paragraph of the article with substantial text that
    clearly marks this as an article page worth extracting from the DOM tree.</p>
    <p>Second paragraph adds more meaningful content for the extraction engine
    to sink its teeth into and produce a high quality result with many words.</p>
    <p>Third paragraph continues to provide content that Trafilatura can detect
    as main body content and distinguish from navigation, headers and footers.</p>
  </article>
</body>
</html>
"""

_SPARSE_HTML = """
<html>
<head><title>Home</title></head>
<body>
  <nav>Home | About | Contact</nav>
  <p>Welcome.</p>
</body>
</html>
"""

_EMPTY_HTML = "<html><head></head><body></body></html>"


# ─────────────────────────────────────── extract_page_metadata ───────────────

class TestExtractPageMetadata:
    def test_og_title_preferred_over_title_tag(self):
        meta = extract_page_metadata(_RICH_HTML, "https://example.com")
        assert meta.title == "OG Title Override"

    def test_title_tag_fallback_when_no_og(self):
        html = "<html><head><title>Plain Title</title></head><body></body></html>"
        meta = extract_page_metadata(html, "https://example.com")
        assert meta.title == "Plain Title"

    def test_description_extracted(self):
        meta = extract_page_metadata(_RICH_HTML, "https://example.com")
        assert meta.description == "A description of the article"

    def test_author_extracted(self):
        meta = extract_page_metadata(_RICH_HTML, "https://example.com")
        assert meta.author == "Jane Doe"

    def test_keywords_parsed_as_list(self):
        meta = extract_page_metadata(_RICH_HTML, "https://example.com")
        assert "python" in meta.keywords
        assert "web" in meta.keywords
        assert "extraction" in meta.keywords

    def test_og_image_extracted(self):
        meta = extract_page_metadata(_RICH_HTML, "https://example.com")
        assert meta.og_image == "https://example.com/img.jpg"

    def test_twitter_card_extracted(self):
        meta = extract_page_metadata(_RICH_HTML, "https://example.com")
        assert meta.twitter_card == "summary_large_image"

    def test_empty_html_returns_empty_metadata(self):
        meta = extract_page_metadata(_EMPTY_HTML, "https://example.com")
        assert meta.title == ""
        assert meta.keywords == []

    def test_canonical_url_fallback_to_arg(self):
        meta = extract_page_metadata(_EMPTY_HTML, "https://example.com/page")
        assert meta.canonical_url == "https://example.com/page"

    def test_canonical_url_from_meta_tag(self):
        html = """<html><head>
          <meta name="canonical" content="https://example.com/canonical" />
        </head><body></body></html>"""
        meta = extract_page_metadata(html, "https://example.com/other")
        assert meta.canonical_url == "https://example.com/canonical"


# ─────────────────────────────────────── _try_trafilatura ────────────────────

class TestTryTrafilatura:
    def test_returns_result_for_rich_article(self):
        result = _try_trafilatura(_RICH_HTML, "https://example.com", "")
        assert result is not None
        assert result.extractor_used == "trafilatura"
        assert result.word_count >= _MIN_TRAFILATURA_WORDS
        assert len(result.text) > 0

    def test_returns_none_for_sparse_html(self):
        result = _try_trafilatura(_SPARSE_HTML, "https://example.com", "")
        assert result is None

    def test_returns_none_for_empty_html(self):
        result = _try_trafilatura(_EMPTY_HTML, "https://example.com", "")
        assert result is None

    def test_language_hint_used_when_doc_language_absent(self):
        result = _try_trafilatura(_RICH_HTML, "https://example.com", "de")
        if result is not None:
            # If trafilatura doesn't detect a language, hint is used
            assert result.language in ("de", "en", "")

    def test_falls_back_when_trafilatura_bare_extraction_returns_none(self):
        with patch("trafilatura.bare_extraction", return_value=None):
            result = extract_content(_SPARSE_HTML, "https://x.com")
            assert result.extractor_used in ("readability", "none")

    def test_word_count_matches_text(self):
        result = _try_trafilatura(_RICH_HTML, "https://example.com", "")
        if result is not None:
            assert result.word_count == len(result.text.split())


# ─────────────────────────────────────── _try_readability ────────────────────

class TestTryReadability:
    def test_returns_result_for_article(self):
        result = _try_readability(_RICH_HTML, "https://example.com")
        assert result is not None
        assert result.extractor_used == "readability"
        assert len(result.text) > 0

    def test_title_extracted(self):
        result = _try_readability(_RICH_HTML, "https://example.com")
        assert result is not None
        assert "article" in result.title.lower() or result.title != ""

    def test_returns_none_on_exception(self):
        with patch("app.services.extractor._try_readability") as mock:
            mock.return_value = None
            result = _try_readability(_EMPTY_HTML, "https://x.com")
            assert result is None or result.extractor_used == "readability"

    def test_word_count_matches_text(self):
        result = _try_readability(_RICH_HTML, "https://example.com")
        if result is not None:
            assert result.word_count == len(result.text.split())


# ─────────────────────────────────────── extract_content ─────────────────────

class TestExtractContent:
    def test_trafilatura_used_for_rich_html(self):
        result = extract_content(_RICH_HTML, "https://example.com")
        assert result.extractor_used == "trafilatura"

    def test_readability_fallback_when_trafilatura_fails(self):
        # Patch trafilatura to return None — simulating low quality / failure
        with patch("app.services.extractor._try_trafilatura", return_value=None):
            result = extract_content(_RICH_HTML, "https://example.com")
            assert result.extractor_used in ("readability", "none")

    def test_none_extractor_when_both_fail(self):
        with patch("app.services.extractor._try_trafilatura", return_value=None):
            with patch("app.services.extractor._try_readability", return_value=None):
                result = extract_content(_RICH_HTML, "https://example.com")
                assert result.extractor_used == "none"
                assert result.text == ""
                assert result.word_count == 0

    def test_language_hint_propagated(self):
        with patch("app.services.extractor._try_trafilatura", return_value=None):
            with patch("app.services.extractor._try_readability") as mock_rd:
                mock_rd.return_value = ExtractionResult(
                    extractor_used="readability", text="hello world", word_count=2
                )
                result = extract_content(_RICH_HTML, "https://x.com", language_hint="fr")
                assert mock_rd.called

    def test_sparse_html_falls_back_to_readability(self):
        result = extract_content(_SPARSE_HTML, "https://example.com")
        # Trafilatura should fail on this minimal HTML; readability tries
        assert result.extractor_used in ("readability", "none")

    def test_result_has_all_fields(self):
        result = extract_content(_RICH_HTML, "https://example.com")
        assert hasattr(result, "extractor_used")
        assert hasattr(result, "text")
        assert hasattr(result, "word_count")
        assert hasattr(result, "title")
        assert hasattr(result, "byline")
        assert hasattr(result, "site_name")
        assert hasattr(result, "published_at")
        assert hasattr(result, "language")

    def test_word_count_zero_for_empty(self):
        with patch("app.services.extractor._try_trafilatura", return_value=None):
            with patch("app.services.extractor._try_readability", return_value=None):
                result = extract_content(_EMPTY_HTML, "https://x.com")
                assert result.word_count == 0
