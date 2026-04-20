# ---------------------------------------------------------------------------
# api/fetch.py — POST /v1/fetch  (thin route)
#
# Delegates to:
#   services/fetcher.py   — async HTTP fetch with guards
#   services/extractor.py — Trafilatura + readability-lxml extraction pipeline
#
# This handler never contains extraction or HTTP logic.
# ---------------------------------------------------------------------------
from __future__ import annotations

import time
from datetime import datetime, timezone
from http import HTTPStatus

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.errors import ErrorCode, ErrorDetail, ErrorEnvelope
from app.core.http_client import get_http_client
from app.core.logging import get_logger
from app.models.common import ResponseError, SearchEnvelope
from app.models.enums import ExtractMode, Provider, Vertical
from app.models.fetch import FetchMeta, FetchRequest, FetchResult, PageMetadata
from app.services.cache import get_cache_service
from app.services.extractor import ExtractionResult, extract_content, extract_page_metadata
from app.services.fetcher import (
    FetchContentTypeError,
    FetchNetworkError,
    FetchRedirectError,
    FetchSchemeError,
    FetchSecurityError,
    FetchSizeError,
    FetchTimeoutError,
    fetch_url,
)

router = APIRouter(tags=["Fetch"])
_log = get_logger(__name__)

# OpenAPI request body examples
_FETCH_EXAMPLES = {
    "main_text": {
        "summary": "Extract article text",
        "value": {"url": "https://en.wikipedia.org/wiki/Python_(programming_language)"},
    },
    "metadata_only": {
        "summary": "Metadata only (fast)",
        "value": {
            "url": "https://example.com/article",
            "extract_mode": "metadata_only",
            "include_metadata": True,
        },
    },
    "raw_html": {
        "summary": "Return raw HTML",
        "value": {
            "url": "https://example.com",
            "extract_mode": "raw_html",
        },
    },
    "with_timeout": {
        "summary": "Custom timeout + include HTML alongside text",
        "value": {
            "url": "https://example.com/article",
            "extract_mode": "main_text",
            "include_html": True,
            "timeout_ms": 5000,
        },
    },
}


@router.post(
    "/v1/fetch",
    response_model=SearchEnvelope[FetchResult],
    summary="Fetch and extract a URL",
    description=(
        "Fetch a single URL and extract its content according to `extract_mode`.  \n\n"
        "**Extraction pipeline**: Trafilatura (primary) → readability-lxml (fallback when "
        "Trafilatura returns no content or fewer than 30 words).  \n\n"
        "**Security guards**: blocks localhost, private IPs (RFC1918), link-local, "
        "cloud metadata endpoints; validates DNS before request; enforces redirect limit; "
        "only `http`/`https` schemes allowed.  \n\n"
        "**Content guards**: rejects non-HTML content types; enforces response size and timeout limits.  \n\n"
        "`extractor_used` in the response indicates which extractor produced the text."
    ),
    openapi_extra={"requestBody": {"content": {"application/json": {"examples": _FETCH_EXAMPLES}}}},
)
async def fetch(body: FetchRequest, request: Request) -> SearchEnvelope:
    request_id = getattr(request.state, "request_id", "unknown")
    t0 = time.perf_counter()
    settings = get_settings()
    client = get_http_client()
    cache = get_cache_service(settings)

    # Resolve per-request timeout (0 = use config default)
    timeout_s = (
        body.timeout_ms / 1000.0
        if body.timeout_ms > 0
        else settings.fetch_default_timeout_ms / 1000.0
    )

    _log.info(
        "fetch.start",
        extra={"request_id": request_id, "url": body.url, "extract_mode": body.extract_mode.value},
    )

    # ── Try cache ────────────────────────────────────────────────────────────
    if cache:
        if cache_entry := cache.get_fetch(body):
            _log.debug("fetch.cache_hit", extra={"request_id": request_id})
            return cache_entry.value

    # ── Fetch ────────────────────────────────────────────────────────────────
    try:
        page = await fetch_url(
            body.url,
            client=client,
            timeout_s=timeout_s,
            max_bytes=settings.fetch_max_response_bytes,
            max_redirects=settings.fetch_max_redirects,
        )
    except FetchSchemeError as exc:
        return _error_envelope(request_id, exc.message, ErrorCode.VALIDATION_ERROR, HTTPStatus.BAD_REQUEST)
    except FetchSecurityError as exc:
        return _error_envelope(request_id, exc.message, ErrorCode.VALIDATION_ERROR, HTTPStatus.FORBIDDEN)
    except FetchRedirectError as exc:
        return _error_envelope(request_id, exc.message, ErrorCode.VALIDATION_ERROR, HTTPStatus.BAD_REQUEST)
    except FetchContentTypeError as exc:
        return _error_envelope(request_id, exc.message, ErrorCode.VALIDATION_ERROR, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
    except FetchSizeError as exc:
        return _error_envelope(request_id, exc.message, ErrorCode.PROVIDER_UPSTREAM_ERROR, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
    except FetchTimeoutError as exc:
        # Try stale cache on timeout
        if cache and settings.cache_stale_on_failure:
            if stale_entry := cache.get_fetch_stale(body):
                _log.warning(
                    "fetch.stale_cache_fallback",
                    extra={"request_id": request_id, "age_seconds": stale_entry.age_seconds},
                )
                return stale_entry.value
        return _error_envelope(request_id, exc.message, ErrorCode.TIMEOUT, HTTPStatus.GATEWAY_TIMEOUT)
    except FetchNetworkError as exc:
        # Try stale cache on network error
        if cache and settings.cache_stale_on_failure:
            if stale_entry := cache.get_fetch_stale(body):
                _log.warning(
                    "fetch.stale_cache_fallback",
                    extra={"request_id": request_id, "age_seconds": stale_entry.age_seconds},
                )
                return stale_entry.value
        return _error_envelope(request_id, exc.message, ErrorCode.PROVIDER_UPSTREAM_ERROR, HTTPStatus.BAD_GATEWAY)

    # ── Extract ──────────────────────────────────────────────────────────────
    extraction = ExtractionResult()  # default: extractor_used='none'
    metadata_obj = None

    if body.include_metadata:
        metadata_obj = extract_page_metadata(page.html, page.url)

    if body.extract_mode == ExtractMode.MAIN_TEXT:
        extraction = extract_content(page.html, page.url, language_hint=body.language)
    # METADATA_ONLY and RAW_HTML: no text extraction needed

    # ── Assemble result ──────────────────────────────────────────────────────
    metadata_out = metadata_obj if metadata_obj is not None else PageMetadata()

    html_out = ""
    if body.extract_mode == ExtractMode.RAW_HTML or body.include_html:
        html_out = page.html

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    result = FetchResult(
        url=page.url,
        requested_url=body.url,
        status_code=page.status_code,
        content_type=page.content_type,
        extract_mode=body.extract_mode,
        metadata=metadata_out,
        extractor_used=extraction.extractor_used,
        title=extraction.title or metadata_out.title,
        byline=extraction.byline,
        site_name=extraction.site_name,
        published_at=extraction.published_at,
        language=extraction.language,
        text=extraction.text,
        word_count=extraction.word_count,
        html=html_out,
    )

    meta = FetchMeta(
        vertical=Vertical.WEB,
        query="",
        language=body.language,
        total_results=1,
        providers_queried=["http"],
        providers_succeeded=["http"],
        providers_failed=[],
        timestamp=datetime.now(tz=timezone.utc),
        extract_mode=body.extract_mode,
        final_url=page.url,
        fetch_status_code=page.status_code,
    )

    _log.info(
        "fetch.done",
        extra={
            "request_id": request_id,
            "url": page.url,
            "extractor_used": extraction.extractor_used,
            "word_count": extraction.word_count,
            "elapsed_ms": elapsed_ms,
        },
    )

    envelope = SearchEnvelope(
        request_id=request_id,
        provider_used=Provider.AUTO,
        took_ms=elapsed_ms,
        meta=meta,
        data=result,
        errors=[],
    )
    
    # Cache successful result
    if cache:
        cache.set_fetch(body, envelope)
    
    return envelope


# ─────────────────────────────────────── helpers ─────────────────────────────

def _error_envelope(
    request_id: str,
    message: str,
    code: ErrorCode,
    status: HTTPStatus,
) -> JSONResponse:
    """Return a JSONResponse in the standard ErrorEnvelope format for fetch-layer errors."""
    body = ErrorEnvelope(
        request_id=request_id,
        status=status.value,
        errors=[ErrorDetail(code=code, message=message)],
    )
    return JSONResponse(status_code=status.value, content=body.model_dump(mode="json"))
