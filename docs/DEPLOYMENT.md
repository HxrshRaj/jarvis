# Local development, Docker and deployment

## Local (no Docker)
```bash
cd backend && python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]" --extra-index-url https://download.pytorch.org/whl/cpu
python -m uvicorn app.main:app --port 8000          # SQLite file backend/jarvis.db, tables auto-created
cd frontend && npm install && npm run dev            # http://localhost:3000
```
Tools may only touch `JARVIS_WORKSPACE_ROOT` (default `./workspace`, which contains a tiny sample project).

## Docker Compose (Postgres + backend + frontend) — verified
```bash
cp .env.example .env     # set POSTGRES_PASSWORD and JARVIS_SECRET_KEY (required; compose refuses to start without them)
docker compose up -d --build
```
- The backend container runs `alembic upgrade head` then uvicorn, as a non-root user; `./workspace` is mounted at `/workspace`.
- Postgres is **not** published to the host. UI: http://localhost:3000, API: http://localhost:8000 (docs at `/docs`).
- The browser only talks to the UI's address; Next.js forwards `/api` to the backend, so the session cookie is first-party. The
  backend address (`BACKEND_URL`) is fixed when the frontend is built.
- Approved test runs execute in the `sandbox` service: no internet, read-only project, limited CPU, memory and processes. Projects that
  need extra packages need them in `sandbox/Dockerfile`.
- Stack verified in development by building all images, starting from an empty database, running the API smoke script and the Playwright suite.

## Sandbox without Compose
Build the image once: `docker build -t jarvis-sandbox ./sandbox`. With Docker running, every approved test run then gets its own
throwaway container. Without Docker, approved runs are refused unless you set `JARVIS_SANDBOX=host`.

## Monitoring
- **Metrics:** `GET /metrics` (Prometheus format) needs `Authorization: Bearer $JARVIS_METRICS_TOKEN`. Example scrape config:
  [`ops/prometheus.yml`](../ops/prometheus.yml); Grafana dashboard: import [`ops/grafana-dashboard.json`](../ops/grafana-dashboard.json).
- **Traces:** set `OTEL_EXPORTER_OTLP_ENDPOINT` to any OTLP/HTTP collector (Jaeger, Grafana Tempo, ...). One request is one trace:
  request → task → plan, tools and model calls, with latency, token counts and estimated cost. Prompts, answers, arguments and URLs
  are never exported. Costs need `JARVIS_PRICE_*`. The same totals are stored with each task (`verification.usage`).

## Running the tests
```bash
cd backend && python -m pytest -q                      # unit/integration (mocked providers)
cd frontend && npm run lint && npm test && npm run build
cd frontend && npx playwright install chromium         # once (or E2E_CHANNEL=chrome to reuse installed Chrome)
cd frontend && npx playwright test                      # needs the stack running (docker compose up or dev servers)
python -m app.services.evals                            # deterministic evaluation suite
```

## Deploying beyond localhost (checklist, not a certification)
1. Set a long random `JARVIS_SECRET_KEY`; set `JARVIS_CORS_ORIGINS` to your exact UI origin(s).
2. Terminate TLS in front of both services; set `JARVIS_COOKIE_SECURE=true` and `JARVIS_METRICS_TOKEN`.
3. Use managed Postgres; run `alembic upgrade head` as a release step.
4. Keep the sandbox: never set `JARVIS_SANDBOX=host` where strangers can sign up and choose the project files.
5. Single backend replica unless you first move task claiming and live token streams off in-process state (rate limits already support Redis) (see ARCHITECTURE.md).
6. Nothing in this repository publishes or deploys itself; no cloud resources are created.
