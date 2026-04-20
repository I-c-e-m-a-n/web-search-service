# ---------------------------------------------------------------------------
# core/errors.py — structured error model and exception hierarchy
# ---------------------------------------------------------------------------
from __future__ import annotations

from enum import Enum
from http import HTTPStatus
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field


# ─────────────────────────────────────────── Error codes ────────────────────

class ErrorCode(str, Enum):
    """Machine-readable error codes returned in every error response."""

    # Generic
    INTERNAL_ERROR = "INTERNAL_ERROR"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    RATE_LIMITED = "RATE_LIMITED"
    TIMEOUT = "TIMEOUT"

    # Search / provider specific
    NO_PROVIDERS_AVAILABLE = "NO_PROVIDERS_AVAILABLE"
    ALL_PROVIDERS_FAILED = "ALL_PROVIDERS_FAILED"
    PROVIDER_UPSTREAM_ERROR = "PROVIDER_UPSTREAM_ERROR"
    PROVIDER_AUTH_ERROR = "PROVIDER_AUTH_ERROR"
    PROVIDER_NOT_FOUND = "PROVIDER_NOT_FOUND"

    # Request
    INVALID_QUERY = "INVALID_QUERY"
    MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"


# ─────────────────────────────────────────── Response model ─────────────────

class ErrorDetail(BaseModel):
    """Single error detail object embedded in an error envelope."""

    code: ErrorCode
    message: str
    field: str | None = Field(default=None, description="Affected request field, if applicable")
    context: dict[str, Any] | None = Field(default=None, description="Extra diagnostic context")


class ErrorEnvelope(BaseModel):
    """Top-level error response body returned for all 4xx / 5xx responses."""

    request_id: str = Field(description="Echoed from X-Request-ID header")
    status: int
    errors: list[ErrorDetail]


# ─────────────────────────────────────────── Exceptions ─────────────────────

class WebSearchServiceError(Exception):
    """Base class for all service-defined exceptions."""

    status_code: int = HTTPStatus.INTERNAL_SERVER_ERROR.value
    default_code: ErrorCode = ErrorCode.INTERNAL_ERROR

    def __init__(
        self,
        message: str,
        *,
        code: ErrorCode | None = None,
        field: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.field = field
        self.context = context

    def to_detail(self) -> ErrorDetail:
        return ErrorDetail(
            code=self.code,
            message=self.message,
            field=self.field,
            context=self.context,
        )


class ValidationError(WebSearchServiceError):
    status_code = HTTPStatus.UNPROCESSABLE_ENTITY.value
    default_code = ErrorCode.VALIDATION_ERROR


class NotFoundError(WebSearchServiceError):
    status_code = HTTPStatus.NOT_FOUND.value
    default_code = ErrorCode.NOT_FOUND


class NoProvidersAvailableError(WebSearchServiceError):
    status_code = HTTPStatus.SERVICE_UNAVAILABLE.value
    default_code = ErrorCode.NO_PROVIDERS_AVAILABLE


class AllProvidersFailed(WebSearchServiceError):
    status_code = HTTPStatus.BAD_GATEWAY.value
    default_code = ErrorCode.ALL_PROVIDERS_FAILED


class ProviderUpstreamError(WebSearchServiceError):
    status_code = HTTPStatus.BAD_GATEWAY.value
    default_code = ErrorCode.PROVIDER_UPSTREAM_ERROR


class ProviderAuthError(WebSearchServiceError):
    status_code = HTTPStatus.UNAUTHORIZED.value
    default_code = ErrorCode.PROVIDER_AUTH_ERROR


class ProviderNotFoundError(WebSearchServiceError):
    status_code = HTTPStatus.NOT_FOUND.value
    default_code = ErrorCode.PROVIDER_NOT_FOUND


class TimeoutError(WebSearchServiceError):
    status_code = HTTPStatus.GATEWAY_TIMEOUT.value
    default_code = ErrorCode.TIMEOUT


class RateLimitedError(WebSearchServiceError):
    status_code = HTTPStatus.TOO_MANY_REQUESTS.value
    default_code = ErrorCode.RATE_LIMITED


# ─────────────────────────────────────────── FastAPI handlers ────────────────

def _make_error_response(request: Request, exc: WebSearchServiceError) -> JSONResponse:
    request_id = request.state.request_id if hasattr(request.state, "request_id") else "unknown"
    body = ErrorEnvelope(
        request_id=request_id,
        status=exc.status_code,
        errors=[exc.to_detail()],
    )
    return JSONResponse(status_code=exc.status_code, content=body.model_dump(mode="json"))


async def web_search_service_error_handler(
    request: Request,
    exc: WebSearchServiceError,
) -> JSONResponse:
    return _make_error_response(request, exc)


async def generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    from app.core.logging import get_logger

    log = get_logger(__name__)
    log.exception("Unhandled exception: %s", exc)
    err = WebSearchServiceError("An unexpected error occurred")
    return _make_error_response(request, err)
