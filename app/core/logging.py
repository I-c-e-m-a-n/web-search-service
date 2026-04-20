# ---------------------------------------------------------------------------
# core/logging.py — structured JSON logger factory
# ---------------------------------------------------------------------------
from __future__ import annotations

import logging
import sys
from typing import TYPE_CHECKING

from pythonjsonlogger.json import JsonFormatter

if TYPE_CHECKING:
    from app.core.config import Settings

_CONFIGURED = False


class _ServiceJsonFormatter(JsonFormatter):
    """Adds `service` and `environment` fields to every log record."""

    def __init__(self, service: str, environment: str, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self._service = service
        self._environment = environment

    def add_fields(
        self,
        log_record: dict,
        record: logging.LogRecord,
        message_dict: dict,
    ) -> None:
        super().add_fields(log_record, record, message_dict)
        log_record.setdefault("service", self._service)
        log_record.setdefault("environment", self._environment)
        log_record.setdefault("level", record.levelname)
        log_record.pop("levelname", None)
        log_record.pop("color_message", None)


def configure_logging(settings: "Settings") -> None:
    """Configure root logger once at startup.

    Calling this multiple times is a no-op after the first call.
    """
    global _CONFIGURED
    if _CONFIGURED:
        return

    handler = logging.StreamHandler(sys.stdout)

    if settings.log_format == "json":
        fmt = _ServiceJsonFormatter(
            service=settings.app_name,
            environment=settings.environment,
            fmt="%(asctime)s %(name)s %(level)s %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
        handler.setFormatter(fmt)
    else:
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S",
            )
        )

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(getattr(logging, settings.log_level, logging.INFO))

    # Silence noisy third-party loggers
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """Convenience wrapper; use module __name__ as the name."""
    return logging.getLogger(name)
