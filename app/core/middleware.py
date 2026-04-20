# ---------------------------------------------------------------------------
# core/middleware.py — request ID injection + access logging
# ---------------------------------------------------------------------------
from __future__ import annotations

import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging import get_logger

_log = get_logger(__name__)

_REQUEST_ID_HEADER = "X-Request-ID"
_RESPONSE_TIME_HEADER = "X-Response-Time-Ms"


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Assigns a unique request ID to every request.

    - Reads `X-Request-ID` from the incoming headers if present, otherwise
      generates a new UUID-v4.
    - Stores the ID on `request.state.request_id`.
    - Echoes it back in the response via `X-Request-ID`.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get(_REQUEST_ID_HEADER) or str(uuid.uuid4())
        request.state.request_id = request_id

        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)

        response.headers[_REQUEST_ID_HEADER] = request_id
        response.headers[_RESPONSE_TIME_HEADER] = str(elapsed_ms)

        _log.info(
            "access",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": elapsed_ms,
                "client": request.client.host if request.client else None,
            },
        )

        return response
