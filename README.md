# web-search-service

Standalone HTTP microservice that aggregates web search results from multiple providers (SearXNG, DuckDuckGo, Brave, Serper) behind a single OpenAPI interface.

No dependencies on any external bot, orchestrator, or project code.

## Why this exists

Search providers fail, rate-limit, and change their schemas independently. This service makes provider failures invisible to callers: a per-provider circuit breaker handles fallback automatically, results are merged and deduplicated across providers, and the caller always receives a normalized `SearchEnvelope` regardless of which provider responded. The security layer prevents SSRF attacks on redirect chains.

## What this demonstrates

- **Systems design**: Four-layer architecture (API → Service → Providers → Ranking) with strict boundary enforcement. Each layer has a single responsibility.
- **Resilience engineering**: Per-provider circuit breaker (CLOSED → OPEN → HALF_OPEN) with configurable failure thresholds, exponential backoff with jitter, semaphore-bounded concurrency, and stale-cache fallback.
- **Security**: SSRF guard validates every URL and redirect hop against RFC1918 private ranges, loopback, cloud metadata endpoints (169.254.169.254), and a scheme whitelist.
- **API design**: Pydantic v2 request/response schemas, full OpenAPI spec, request-ID tracing middleware, structured JSON logging throughout.
- **Test coverage**: 111 test functions across 23 test modules covering provider adapters, ranking pipeline, resilience components, security validation, and API contracts.

## Stack

- **FastAPI** + **Pydantic v2** + **httpx**
- Layered architecture: `api → services → providers → ranking`
- JSON structured logging, request-ID middleware, OpenAPI docs

## Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/v1/health` | Service health check with per-provider status |
| GET | `/v1/capabilities` | Service capability manifest |
| GET | `/v1/providers` | List registered providers with circuit breaker health |
| POST | `/v1/search` | Web search (legacy alias) |
| POST | `/v1/search/web` | Web search (canonical) |
| POST | `/v1/search/news` | News search |
| POST | `/v1/news` | News search (legacy alias) |
| POST | `/v1/search/images` | Image search |
| POST | `/v1/images` | Image search (legacy alias) |
| POST | `/v1/fetch` | Fetch and extract URL content |
| GET | `/docs` | Swagger UI |
| GET | `/redoc` | ReDoc UI |
| GET | `/openapi.json` | Raw OpenAPI schema |

## Providers

| ID | Name | Requires Key | Default |
|----|------|-------------|---------|
| `searxng` | SearXNG (self-hosted) | No | Enabled (Docker) |
| `ddgs` | DDGS API (DuckDuckGo) | No | Enabled (Docker) |
| `ddg` | DuckDuckGo HTML | No | Disabled |
| `brave` | Brave Search | Yes (`BRAVE_API_KEY`) | Disabled |
| `serper` | Serper (Google) | Yes (`SERPER_API_KEY`) | Disabled |
| `serpapi` | SerpAPI | Yes (`SERPAPI_API_KEY`) | Disabled |

## Quick Start

### Docker Compose (Recommended)

Full local stack with SearXNG + DDGS providers:

```bash
docker compose -f docker/docker-compose.yml up --build
```

Services available:
- web-search-service: http://localhost:8080
- SearXNG: http://localhost:8081
- DDGS API: http://localhost:8000
- Swagger UI: http://localhost:8080/docs

### Local Development (uv)

```bash
# Install uv if not present
curl -LsSf https://astral.sh/uv/install.sh | sh

# Create venv and install
uv venv --python 3.11
source .venv/bin/activate
uv pip install -e ".[dev]"

# Configure and run
cp .env.example .env
uvicorn app.main:app --reload --port 8080
```

### Local Development (pip)

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn app.main:app --reload --port 8080
```

## Run tests

```bash
pytest tests/ -v
```

With coverage:

```bash
pytest tests/ --cov=app --cov-report=term-missing
```

## Client Examples

Copy-paste examples for calling the API:

- **Python**: [`docs/examples/python_client.py`](docs/examples/python_client.py)
- **TypeScript**: [`docs/examples/typescript_client.ts`](docs/examples/typescript_client.ts)

Examples show how to call:
- `/v1/search/web` - Web search
- `/v1/search/news` - News search
- `/v1/search/images` - Image search
- `/v1/fetch` - Fetch and extract URL content

## Configuration

All settings are read from environment variables (or `.env`).
See `.env.example` for the full list.

**Key toggles for local providers:**

| Variable | Default | Description |
|----------|---------|-------------|
| `PROVIDER_SEARXNG_ENABLED` | `true` | Enable SearXNG (self-hosted) |
| `SEARXNG_BASE_URL` | `http://localhost:8081` | SearXNG endpoint |
| `PROVIDER_DDGS_ENABLED` | `true` | Enable DDGS API server |
| `DDGS_BASE_URL` | `http://localhost:8000` | DDGS endpoint |
| `PROVIDER_DDG_ENABLED` | `false` | Legacy DDG scraper (disabled) |
| `PROVIDER_BRAVE_ENABLED` | `false` | Enable Brave Search (requires key) |

**External providers** (require API keys in `.env`):
- `BRAVE_API_KEY` - Brave Search
- `SERPER_API_KEY` - Serper.dev
- `SERPAPI_API_KEY` - SerpAPI

## Known Limitations

- **No persistent storage**: Results are cached in-memory only. Cache is lost on restart.
- **DDGS rate limits**: The DuckDuckGo scraper is subject to upstream rate limiting. For production use, prefer the self-hosted SearXNG provider.
- **Result quality varies by provider**: Ranking is scored on freshness and relevance signals, not semantic relevance. Results are not re-ranked by a learned model.
- **SearXNG requires self-hosting**: The default Docker Compose stack includes a SearXNG container. If you do not run the full stack, SearXNG will be unavailable and the service will fall back to other enabled providers.
- **No authentication**: The API has no built-in auth layer. If exposed publicly, place behind a reverse proxy with authentication.

## License

MIT
