# ---------------------------------------------------------------------------
# tests/unit/test_config.py
# ---------------------------------------------------------------------------
from __future__ import annotations

import pytest

from app.core.config import Settings


def test_defaults():
    s = Settings()
    assert s.app_name == "web-search-service"
    assert s.port == 8080
    assert s.provider_ddg_enabled is True
    assert s.provider_brave_enabled is False
    assert s.default_max_results == 10


def test_enabled_providers_ddg_only():
    s = Settings(provider_ddg_enabled=True, provider_brave_enabled=False, provider_serper_enabled=False)
    assert s.enabled_providers() == ["ddg"]


def test_enabled_providers_brave_requires_key():
    s = Settings(provider_brave_enabled=True, brave_api_key="")
    assert "brave" not in s.enabled_providers()


def test_enabled_providers_brave_with_key():
    s = Settings(provider_brave_enabled=True, brave_api_key="sk-test")
    assert "brave" in s.enabled_providers()


def test_log_level_normalised():
    s = Settings(log_level="debug")
    assert s.log_level == "DEBUG"


def test_environment_normalised():
    s = Settings(environment="Production")
    assert s.environment == "production"
