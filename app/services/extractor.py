# ---------------------------------------------------------------------------
# services/extractor.py — content extraction pipeline
#
# Primary:  Trafilatura  (bare_extraction → text + structured metadata)
# Fallback: readability-lxml (when Trafilatura returns None or < MIN_WORDS)
#
# Quality gate:
#   If Trafilatura produces fewer than MIN_TRAFILATURA_WORDS words of text it
#   is considered a low-quality extraction and readability is tried instead.
#   If readability also fails, extractor_used is set to 'none' and text is "".
#
# extractor_used values: 'trafilatura' | 'readability' | 'none'
#
# Metadata (<head> tag parsing) is handled separately by extract_page_metadata()
# so callers can skip it when include_metadata=False.
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.logging import get_logger
from app.models.fetch import PageMetadata

_log = get_logger(__name__)

# Word-count threshold below which Trafilatura output is considered too sparse
_MIN_TRAFILATURA_WORDS = 30

# ─────────────────────────────────────── metadata helpers ────────────────────

_META_RE = re.compile(
    r'<meta\s[^>]*(?:name|property)=["\']([^"\']+)["\'][^>]*content=["\']([^"\']*)["\'][^>]*/?>|'
    r'<meta\s[^>]*content=["\']([^"\']*)["\'][^>]*(?:name|property)=["\']([^"\']+)["\'][^>]*/?>',
    re.IGNORECASE | re.DOTALL,
)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")


def extract_page_metadata(html: str, url: str) -> PageMetadata:
    """Parse <meta> and OG/Twitter tags plus <title> into a PageMetadata instance."""
    meta: dict[str, str] = {}
    for m in _META_RE.finditer(html):
        name = (m.group(1) or m.group(4) or "").lower().strip()
        value = (m.group(2) or m.group(3) or "").strip()
        if name and value:
            meta[name] = value

    title_match = _TITLE_RE.search(html)
    title = _TAG_RE.sub("", title_match.group(1)).strip() if title_match else ""

    return PageMetadata(
        title=meta.get("og:title", title),
        description=meta.get("description", meta.get("og:description", "")),
        author=meta.get("author", ""),
        language=meta.get("language", meta.get("og:locale", "")),
        canonical_url=meta.get("canonical", url),
        og_title=meta.get("og:title", ""),
        og_description=meta.get("og:description", ""),
        og_image=meta.get("og:image", ""),
        og_type=meta.get("og:type", ""),
        twitter_card=meta.get("twitter:card", ""),
        keywords=[k.strip() for k in meta.get("keywords", "").split(",") if k.strip()],
    )


# ─────────────────────────────────────── extraction result ───────────────────

@dataclass
class ExtractionResult:
    """Structured output from the extraction pipeline."""
    extractor_used: str = "none"   # 'trafilatura' | 'readability' | 'none'
    text: str = ""
    word_count: int = 0
    title: str = ""
    byline: str = ""
    site_name: str = ""
    published_at: str = ""
    language: str = ""


# ─────────────────────────────────────── primary: trafilatura ────────────────

def _try_trafilatura(html: str, url: str, language_hint: str) -> ExtractionResult | None:
    """Run Trafilatura. Returns None when output is absent or below quality threshold."""
    try:
        import trafilatura

        doc = trafilatura.bare_extraction(
            html,
            url=url or None,
            include_comments=False,
            include_tables=True,
            fast=True,              # skip internal fallback; we manage fallback ourselves
            favor_precision=False,  # favor recall
        )
        if doc is None:
            _log.debug("extractor.trafilatura.none", extra={"url": url})
            return None

        text: str = doc.text or ""
        word_count = len(text.split()) if text else 0

        if word_count < _MIN_TRAFILATURA_WORDS:
            _log.debug(
                "extractor.trafilatura.low_quality",
                extra={"url": url, "word_count": word_count, "threshold": _MIN_TRAFILATURA_WORDS},
            )
            return None

        return ExtractionResult(
            extractor_used="trafilatura",
            text=text,
            word_count=word_count,
            title=doc.title or "",
            byline=doc.author or "",
            site_name=doc.sitename or "",
            published_at=doc.date or "",
            language=doc.language or language_hint,
        )

    except Exception as exc:  # noqa: BLE001
        _log.warning("extractor.trafilatura.error", extra={"url": url, "error": str(exc)})
        return None


# ─────────────────────────────────────── fallback: readability-lxml ──────────

_MULTI_WS_RE = re.compile(r"\s{2,}")


def _try_readability(html: str, url: str) -> ExtractionResult | None:
    """Run readability-lxml. Returns None on import failure or parse error."""
    try:
        from readability import Document

        doc = Document(html, url=url or None)
        summary_html = doc.summary(html_partial=False)

        # Strip HTML tags from summary to get plain text
        text = _TAG_RE.sub(" ", summary_html)
        text = _MULTI_WS_RE.sub(" ", text).strip()
        word_count = len(text.split()) if text else 0

        return ExtractionResult(
            extractor_used="readability",
            text=text,
            word_count=word_count,
            title=doc.title() or "",
        )

    except Exception as exc:  # noqa: BLE001
        _log.warning("extractor.readability.error", extra={"url": url, "error": str(exc)})
        return None


# ─────────────────────────────────────── public API ──────────────────────────

def extract_content(
    html: str,
    url: str,
    language_hint: str = "",
) -> ExtractionResult:
    """Run the full extraction pipeline and return an ExtractionResult.

    Pipeline:
        1. Try Trafilatura (bare_extraction).
        2. If None or word_count < MIN_TRAFILATURA_WORDS → try readability-lxml.
        3. If both fail → return empty ExtractionResult with extractor_used='none'.

    Args:
        html:          Raw HTML string of the fetched page.
        url:           Final URL (used as context hint by extractors).
        language_hint: Optional BCP-47 language code from the request.
    """
    result = _try_trafilatura(html, url, language_hint)
    if result is not None:
        _log.debug("extractor.used", extra={"extractor": "trafilatura", "url": url, "words": result.word_count})
        return result

    result = _try_readability(html, url)
    if result is not None:
        _log.debug("extractor.used", extra={"extractor": "readability", "url": url, "words": result.word_count})
        return result

    _log.info("extractor.no_content", extra={"url": url})
    return ExtractionResult(extractor_used="none")
