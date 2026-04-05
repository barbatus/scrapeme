# ScrapeMe

A web scraping and LLM extraction API that turns URLs or search queries into structured data.

Given a list of URLs (or a search query), ScrapeMe:
1. Fetches each page through a hardened anti-detect browser (Camoufox/Firefox) with optional residential proxy
2. Handles bot protection (reCAPTCHA v2 Enterprise, PerimeterX press-and-hold, Cloudflare, DataDome) via CapSolver / 2Captcha
3. Converts the rendered HTML to markdown
4. Runs an LLM over the markdown to extract structured data against a user-provided JSON schema
5. Returns the results along with per-URL stats, AI usage, and a full cost breakdown (infra, proxy, captcha, AI)

## Architecture

```
┌─────────┐    ┌──────────────┐    ┌─────────────────┐    ┌──────────────┐
│  API    │───▶│ orchestrator │───▶│ scrape worker   │───▶│  Camoufox    │
│ FastAPI │    │  (admin)     │    │  (1 batch/pod)  │    │  + proxy     │
└─────────┘    │              │    └─────────────────┘    └──────────────┘
               │              │    ┌─────────────────┐    ┌──────────────┐
               │              │───▶│  agent worker   │───▶│  OpenRouter  │
               │              │    │  (threads x50)  │    │  (LLMs)      │
               └──────────────┘    └─────────────────┘    └──────────────┘
                      │
                      ▼
              ┌──────────────┐  ┌────────────┐  ┌──────────┐
              │  Postgres    │  │  RabbitMQ  │  │  Redis   │
              │  (state)     │  │  (queues)  │  │  (cache) │
              └──────────────┘  └────────────┘  └──────────┘
```

- **api** — FastAPI endpoint that creates an execution and returns results synchronously or asynchronously.
- **orchestrator (worker-admin)** — Drives the scrape graph: search → dispatch → drain → extract.
- **scrape worker** — Runs Camoufox page scrapes in parallel batches; handles bot detection and retries.
- **agent worker** — Runs LLM extraction tasks via OpenRouter.
- **Postgres** — Execution state and results.
- **RabbitMQ** — Celery task queues with priority support.
- **Redis** — Per-URL scrape cache (24h TTL) and progress pub/sub.

## Endpoints

- `POST /api/v2/scrape` — Scrape URLs / run a search. See `app/api/schemas.py::ScrapeRequest` for the full request shape.
- `GET /api/v2/scrape/{execution_id}` — Poll an async execution's status and result.

Example:

```bash
curl -X POST http://localhost:8000/api/v2/scrape \
  -H "Content-Type: application/json" \
  -d '{
    "urls": ["https://www.bloomberg.com/news/articles/..."],
    "use_proxy": true,
    "use_cache": false,
    "prompt": "Extract the article headline and author",
    "schema": {
      "type": "object",
      "properties": {
        "headline": {"type": "string"},
        "author": {"type": "string"}
      }
    }
  }'
```

## Running locally

### Prerequisites

- Docker + Docker Compose
- An `.env` file in this directory (copy from `.env.example` if present).

### Start everything

```bash
make docker-up
```

This brings up Postgres, RabbitMQ, Redis, the API (http://localhost:8000), and three Celery workers (scrape, admin, agent).

### Rebuild after code changes

```bash
docker compose up -d --build
```

### Run a test scrape

```bash
make run-local-search   # search → scrape → LLM extract (uses sample query)
```

Or hit the API directly:

```bash
curl -X POST http://localhost:8000/api/v2/scrape \
  -H "Content-Type: application/json" \
  -d '{"urls": ["https://httpbin.org/html"]}'
```

### View logs

```bash
docker compose logs -f worker-scrape   # scrape worker
docker compose logs -f worker-admin    # orchestrator
docker compose logs -f api             # API
```

### Stop

```bash
make docker-down
```

## Tests

```bash
make test-api           # unit + integration tests
make test-browser       # full browser scrape tests
```

## Lint, format, typecheck

```bash
make format             # ruff format + fix
make typecheck          # mypy
```
