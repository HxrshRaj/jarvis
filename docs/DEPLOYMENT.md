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
- The backend container runs `alembic upgrade head` then uvicorn (both in one process, `python -m app.serve`), as a non-root user; `./workspace` is mounted at `/workspace`.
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
6. Nothing deploys itself until you connect the repository to Render and Vercel (below).

## Free live demo
Neon (database), Render (backend) and Vercel (UI), all on free plans. Do them in this order.

1. **Neon** → new project, region **Singapore**. Copy the connection string (`postgresql://...?sslmode=require`).
2. **Render** → *New → Blueprint* → this repository. It reads [`render.yaml`](../render.yaml) and asks for:
   - `JARVIS_DATABASE_URL`: the Neon string
   - `JARVIS_LLM_PROVIDER`: `groq`, or `mock` to run without a language model
   - `JARVIS_LLM_API_KEY`: a free key from https://console.groq.com/keys (empty with `mock`)

   Wait until `https://<your-service>.onrender.com/healthz` answers `{"status":"ok"}`.
3. **Vercel** → *Add New → Project* → this repository. Set **Root Directory** to `frontend` and add the environment variable
   `BACKEND_URL` = the Render URL. Deploy. If the Render URL changes, redeploy: it is fixed at build time.

Good to know:
- Render's free service sleeps after 15 minutes without traffic. The sign-in page says "Waking up the server" and continues by itself.
- The backend creates its tables and sample documents on the first start. Guests and their data are deleted after 24 hours or when there are
  more than 300. Each guest may run 40 tasks and add 5 documents of up to 200 KB; the evaluation suite is switched off for guests.
- Sign-up is closed (`JARVIS_ALLOW_REGISTRATION=false`), so strangers can only use guest accounts.
- With Groq, visitors' questions and the matching document excerpts are sent to Groq.
- Render has no Docker, so `JARVIS_SANDBOX=host` is set there. That is acceptable only because visitors cannot add or change files in the
  sample project: the code that runs is the code in this repository.
- `JARVIS_CLIENT_IP_HEADER` trusts the address that Vercel passes on. Someone calling the Render URL directly can fake it; the limits per
  account and per guest still apply.
