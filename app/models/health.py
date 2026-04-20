# ---------------------------------------------------------------------------
# models/health.py — health and readiness response schemas
# ---------------------------------------------------------------------------
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class ComponentStatus(str, Enum):
    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"


class ComponentHealth(BaseModel):
    name: str
    status: ComponentStatus
    detail: dict[str, Any] = Field(default_factory=dict)


class HealthResponse(BaseModel):
    status: ComponentStatus
    version: str
    environment: str
    uptime_seconds: float
    timestamp: datetime
    components: list[ComponentHealth] = Field(default_factory=list)
