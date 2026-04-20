# ---------------------------------------------------------------------------
# main.py — FastAPI application factory and lifespan
# ---------------------------------------------------------------------------
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api import capabilities, fetch, health, images, news, providers, search
from app.core.config import get_settings
from app.core.errors import (
    ErrorCode,
    ErrorDetail,
    ErrorEnvelope,
    WebSearchServiceError,
    generic_exception_handler,
    web_search_service_error_handler,
)
from app.core.http_client import close_http_client, get_http_client, init_http_client
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestIDMiddleware
from app.providers import registry

_log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup and shutdown tasks."""
    settings = get_settings()
    configure_logging(settings)

    _log.info(
        "startup",
        extra={
            "service": settings.app_name,
            "version": settings.app_version,
            "environment": settings.environment,
        },
    )

    await init_http_client(settings)
    registry.build_registry(settings, get_http_client())

    enabled = registry.get_enabled()
    _log.info("providers ready: %s", [p.provider_id for p in enabled])

    yield

    _log.info("shutdown: closing HTTP client")
    await close_http_client()


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Standalone HTTP microservice for multi-provider web search aggregation.  "
            "Plug-and-play: no external project dependencies."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # ----------------------------------------------------------------- Middleware
    app.add_middleware(RequestIDMiddleware)

    # ----------------------------------------------------------------- Exception handlers
    app.add_exception_handler(WebSearchServiceError, web_search_service_error_handler)
    app.add_exception_handler(Exception, generic_exception_handler)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "unknown")
        errors = [
            ErrorDetail(
                code=ErrorCode.VALIDATION_ERROR,
                message=str(err.get("msg", "Validation error")),
                field=".".join(str(loc) for loc in err.get("loc", [])),
                context={"input": err.get("input")},
            )
            for err in exc.errors()
        ]
        body = ErrorEnvelope(request_id=request_id, status=422, errors=errors)
        return JSONResponse(status_code=422, content=body.model_dump(mode="json"))

    # ----------------------------------------------------------------- Routes
    app.include_router(health.router)
    app.include_router(capabilities.router)
    app.include_router(providers.router)
    app.include_router(search.router)
    app.include_router(news.router)
    app.include_router(images.router)
    app.include_router(fetch.router)

    # ----------------------------------------------------------------- OpenAPI schema injection
    # ErrorEnvelope is returned via JSONResponse (not a route response_model), so FastAPI
    # does not auto-register it.  We patch the generated schema to include it explicitly.
    _original_openapi = app.openapi

    def _patched_openapi() -> dict:
        from fastapi.openapi.utils import get_openapi

        if app.openapi_schema:
            return app.openapi_schema

        schema = _original_openapi()
        envelope_schema = ErrorEnvelope.model_json_schema()
        schema.setdefault("components", {}).setdefault("schemas", {})["ErrorEnvelope"] = envelope_schema
        app.openapi_schema = schema
        return schema

    app.openapi = _patched_openapi  # type: ignore[method-assign]

    return app


app = create_app()
