# ---------------------------------------------------------------------------
# core/config.py — centralised settings loaded from env / .env file
# ---------------------------------------------------------------------------
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration for the web-search-service.

    Values are read from environment variables (case-insensitive).
    A `.env` file in the project root is loaded automatically when
    `python-dotenv` is present.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ------------------------------------------------------------------ App
    app_name: str = "web-search-service"
    app_version: str = "0.1.0"
    environment: Literal["development", "staging", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "text"] = "json"

    # ------------------------------------------------------------------ Server
    host: str = "0.0.0.0"
    port: int = Field(default=8080, ge=1, le=65535)
    workers: int = Field(default=1, ge=1)

    # ------------------------------------------------------------------ HTTP client
    http_timeout_connect_s: float = Field(default=5.0, gt=0)
    http_timeout_read_s: float = Field(default=15.0, gt=0)
    http_timeout_total_s: float = Field(default=30.0, gt=0)
    http_max_connections: int = Field(default=100, ge=1)
    http_max_keepalive: int = Field(default=20, ge=1)

    # ------------------------------------------------------------------ Search
    default_max_results: int = Field(default=10, ge=1, le=100)
    default_language: str = "en"
    default_safe_search: bool = True

    # ------------------------------------------------------------------ Provider toggles
    provider_searxng_enabled: bool = False  # SearXNG self-hosted (preferred for AUTO)
    provider_ddgs_enabled: bool = False     # DDGS JSON API server (AUTO fallback after SearXNG)
    provider_brave_enabled: bool = False
    provider_serper_enabled: bool = False
    provider_serpapi_enabled: bool = False
    provider_ddg_enabled: bool = True       # DuckDuckGo HTML scraper (legacy fallback)

    # ------------------------------------------------------------------ Provider credentials
    searxng_api_key: str = ""               # optional — only if instance requires auth
    brave_api_key: str = ""
    serper_api_key: str = ""
    serpapi_api_key: str = ""

    # ------------------------------------------------------------------ Provider endpoints
    searxng_base_url: str = ""              # e.g. http://localhost:8080
    ddgs_base_url: str = ""                 # e.g. http://localhost:8000 (DDGS API server)
    brave_search_url: str = "https://api.search.brave.com/res/v1/web/search"
    serper_search_url: str = "https://google.serper.dev/search"
    serpapi_search_url: str = "https://serpapi.com/search"
    ddg_search_url: str = "https://html.duckduckgo.com/html/"

    # ------------------------------------------------------------------- Fetch
    fetch_max_response_bytes: int = Field(
        default=5 * 1024 * 1024,  # 5 MB
        ge=1,
        description="Maximum response body size in bytes for POST /v1/fetch; larger responses are rejected",
    )
    fetch_default_timeout_ms: int = Field(
        default=15_000,
        ge=500,
        le=60_000,
        description="Default fetch timeout in milliseconds when request.timeout_ms is 0",
    )
    fetch_max_redirects: int = Field(
        default=5,
        ge=0,
        le=20,
        description="Maximum number of redirects to follow for a single fetch request",
    )
    fetch_security_enforce_private_ip_block: bool = Field(
        default=True,
        description="When True, block localhost, RFC1918 private IPs, and link-local addresses",
    )
    fetch_security_enforce_cloud_metadata_block: bool = Field(
        default=True,
        description="When True, block known cloud metadata endpoints (169.254.169.254, etc.)",
    )

    # ------------------------------------------------------------------ Ranking
    ranking_dedup_enabled: bool = True
    ranking_dedup_similarity_threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    ranking_score_weights_freshness: float = Field(default=0.2, ge=0.0, le=1.0)
    ranking_score_weights_relevance: float = Field(default=0.8, ge=0.0, le=1.0)
    # Domain diversity: cap results per domain before final truncation
    ranking_diversity_enabled: bool = True
    ranking_diversity_max_per_domain: int = Field(default=3, ge=1, le=50)
    # News vertical: multiply the freshness weight by this factor (clamped to 1.0 total)
    ranking_news_freshness_weight_boost: float = Field(default=1.5, ge=1.0, le=5.0)

    # ------------------------------------------------------------------- Cache
    cache_enabled: bool = Field(
        default=True,
        description="Enable in-memory caching for search and fetch results",
    )
    cache_ttl_web_search_seconds: int = Field(
        default=300,  # 5 minutes
        ge=0,
        le=3600,
        description="TTL for web search cache entries in seconds",
    )
    cache_ttl_news_search_seconds: int = Field(
        default=180,  # 3 minutes (news changes faster)
        ge=0,
        le=3600,
        description="TTL for news search cache entries in seconds",
    )
    cache_ttl_image_search_seconds: int = Field(
        default=300,  # 5 minutes
        ge=0,
        le=3600,
        description="TTL for image search cache entries in seconds",
    )
    cache_ttl_fetch_seconds: int = Field(
        default=600,  # 10 minutes (content less likely to change)
        ge=0,
        le=3600,
        description="TTL for fetch cache entries in seconds",
    )
    cache_stale_on_failure: bool = Field(
        default=True,
        description="Return stale cached results on provider failure when available",
    )

    # ------------------------------------------------------------------- Resilience
    resilience_retry_max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Maximum retry attempts for transient provider failures",
    )
    resilience_retry_base_delay_seconds: float = Field(
        default=1.0,
        ge=0.1,
        le=60.0,
        description="Base delay between retries (exponential backoff)",
    )
    resilience_circuit_failure_threshold: int = Field(
        default=5,
        ge=1,
        le=20,
        description="Failures before opening circuit breaker",
    )
    resilience_circuit_open_duration_seconds: float = Field(
        default=30.0,
        ge=5.0,
        le=300.0,
        description="Seconds to wait before attempting to close circuit",
    )
    resilience_max_concurrent_requests: int = Field(
        default=50,
        ge=1,
        le=200,
        description="Maximum concurrent provider requests",
    )

    @field_validator("environment", mode="before")
    @classmethod
    def _normalise_env(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, v: str) -> str:
        return v.strip().upper()

    def enabled_providers(self) -> list[str]:
        """Return a list of provider IDs that are currently toggled on."""
        providers: list[str] = []
        if self.provider_searxng_enabled and self.searxng_base_url:
            providers.append("searxng")
        if self.provider_ddgs_enabled and self.ddgs_base_url:
            providers.append("ddgs")
        if self.provider_brave_enabled and self.brave_api_key:
            providers.append("brave")
        if self.provider_serper_enabled and self.serper_api_key:
            providers.append("serper")
        if self.provider_serpapi_enabled and self.serpapi_api_key:
            providers.append("serpapi")
        if self.provider_ddg_enabled:
            providers.append("ddg")
        return providers


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached singleton Settings instance."""
    return Settings()
