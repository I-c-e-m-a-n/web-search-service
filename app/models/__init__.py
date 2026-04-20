# ---------------------------------------------------------------------------
# models/__init__.py — public re-exports for the models package
# ---------------------------------------------------------------------------
from app.models.enums import ExtractMode, Provider, SafeSearch, TimeRange, Vertical
from app.models.common import (
    NormalizedResult,
    ResponseError,
    ResponseMeta,
    DebugInfo,
    SearchEnvelope,
)
from app.models.search import (
    SearchRequest,
    SearchResponse,
    WebSearchMeta,
    InternalSearchResult,
    ProviderBucket,
)
from app.models.news import NewsSearchRequest, NewsSearchResponse, NewsSearchMeta
from app.models.images import ImageResult, ImageSearchRequest, ImageSearchResponse, ImageSearchMeta
from app.models.fetch import FetchRequest, FetchResponse, FetchResult, FetchMeta, PageMetadata
from app.models.health import HealthResponse, ComponentHealth, ComponentStatus
from app.models.provider import ProviderInfo, ProviderStatus, ProvidersResponse, CapabilitiesResponse, CapabilityInfo

__all__ = [
    # enums
    "ExtractMode", "Provider", "SafeSearch", "TimeRange", "Vertical",
    # common
    "NormalizedResult", "ResponseError", "ResponseMeta", "DebugInfo", "SearchEnvelope",
    # web search
    "SearchRequest", "SearchResponse", "WebSearchMeta", "InternalSearchResult", "ProviderBucket",
    # news
    "NewsSearchRequest", "NewsSearchResponse", "NewsSearchMeta",
    # images
    "ImageResult", "ImageSearchRequest", "ImageSearchResponse", "ImageSearchMeta",
    # fetch
    "FetchRequest", "FetchResponse", "FetchResult", "FetchMeta", "PageMetadata",
    # health + provider
    "HealthResponse", "ComponentHealth", "ComponentStatus",
    "ProviderInfo", "ProviderStatus", "ProvidersResponse", "CapabilitiesResponse", "CapabilityInfo",
]
