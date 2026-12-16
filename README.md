# JARVIS — Personal AI Operating System

An independent personal-assistant project that turns natural-language requests into **bounded, permission-checked, verified
task workflows**, with memory, document RAG, voice, screenshot understanding and a small ML/deep-learning routing experiment.
It is inspired by the idea of a fictional assistant and is **not** an official Marvel/Iron Man product.
Author and owner: Harsh Raj.

> **Status: first substantial release, with documented gaps.** Everything listed under "What works" was run and tested.
> Chat, tool calling, streaming and document answers were also run against a real local model (Llama 3.2 3B).
> Vision and speech have only been tested with fakes. See [Known limitations](#known-limitations).

## What works
- **Command center UI** (dark by default, light theme toggle, responsive) with 11 pages: Command Center, Conversations, Tasks,
  Knowledge Base, Documents, Code Assistant, Memory, Tools & Permissions, Models & Providers, Evaluation, Security & Audit.
- **Task engine**: route → bounded plan → validation → approval gate → sandboxed execution → deterministic verification → report.
  States: pending / awaiting approval / running / succeeded / failed / cancelled / partially completed. Cancel (kills running
  processes), bounded retries, idempotent submission, resume after restart, audit trail. A non-zero command exit is never
  reported as plain success.
- **Tools** (typed, permissioned, audited): list/read/search files, statistics, CSV analysis, task history, document search,
  memory search/save, allowlisted command runner (`git status|diff|log` direct; `pytest`/`npm test` need approval).
- **Memory**: explicit saves only, secret refusal, edit/delete/export, global disable switch, separate from chat history.
- **Document RAG**: PDF/text ingestion, chunking, hybrid retrieval (BM25 + neural embeddings in pgvector, RRF, cross-encoder re-ranking), per-user isolation, delete/re-index,
  and a **bounded LangGraph** workflow that verifies citations and says so when evidence is missing.
- **Voice**: push-to-talk (explicit mic permission states, released after each recording), speech-to-text and text-to-speech via
  provider interfaces, browser-local TTS fallback, mute/volume/stop. No continuous listening, no wake word.
- **Look at This**: explicit screenshot upload → configured vision model; validated, not stored, uncertainty caveat shown.
- **ML/DL**: labeled router dataset (synthetic, leakage-controlled), rules baseline vs scikit-learn vs PyTorch, real measured
  results — the PyTorch model did **not** beat the classical baseline ([docs/ML.md](docs/ML.md)).
- **Evaluation harness** (deterministic, versioned, stored) and **observability**: structured logs, OpenTelemetry traces, token-protected `/metrics` with a Grafana dashboard, provider usage
  with measured tokens and optional estimated cost.
- **Sandbox**: approved test runs execute in a locked-down container (no network, read-only, CPU/memory/process limits) and are refused when
  no sandbox is available.
- **Security**: httpOnly cookie sessions with CSRF protection, per-user, per-IP and per-account rate limits (optionally in Redis).
- **Ops**: Alembic migrations (drift-tested), Docker Compose (Postgres + backend + frontend) verified, GitHub Actions workflow.

## Quick start
Requires Python 3.11+ and Node 20+ (or just Docker).

```bash
# A) Docker (Postgres + migrations + UI)
cp .env.example .env        # set POSTGRES_PASSWORD and JARVIS_SECRET_KEY
docker compose up -d --build   # UI http://localhost:3000, API http://localhost:8000/docs

# B) Local, no Docker (SQLite)
cd backend && python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]" --extra-index-url https://download.pytorch.org/whl/cpu
python -m uvicorn app.main:app --port 8000
cd frontend && npm install && npm run dev
```
Create an account in the UI and try "run the tests" against the sample project in `workspace/`. Tools can only touch
`JARVIS_WORKSPACE_ROOT`. Without an LLM provider JARVIS runs in **offline mode** and says so; add a provider in
[docs/PROVIDERS.md](docs/PROVIDERS.md).

## Tests and results (this checkout)
| Suite | Command | Result |
|---|---|---|
| Backend (mocked providers) | `cd backend && python -m pytest -q` | 204 passed + 2 skipped (symlink and Linux-only tests) on Windows, including real PostgreSQL + pgvector, Redis and Docker sandbox |
| Frontend unit/component | `cd frontend && npm run lint && npm test` | 26 passed, `tsc` clean |
| Frontend build | `npm run build` | passes |
| End-to-end (Playwright, real Docker stack on Postgres) | `E2E_CHANNEL=chrome npx playwright test` | 10 passed |
| Deterministic evals | `python -m app.services.evals` | see [retrieval before/after](docs/RAG_MEMORY.md#retrieval-quality-before-and-after) and the Evaluation page |
| ML experiment | `python -m ml.train` | see [docs/ML.md](docs/ML.md) |

GitHub Actions (`.github/workflows/ci.yml`) runs backend tests, frontend lint/tests/build, and the Playwright suite against the real
Docker stack on every push; all three jobs passed on commit `df61391`. Mocked-provider tests are not integration tests of any real provider.

## Documentation
[Architecture](docs/ARCHITECTURE.md) · [Security & privacy](docs/SECURITY.md) · [Tools & permissions](docs/TOOLS.md) ·
[Memory & RAG](docs/RAG_MEMORY.md) · [ML & deep learning](docs/ML.md) · [Providers & voice/vision](docs/PROVIDERS.md) ·
[API](docs/API.md) · [Deployment & Docker](docs/DEPLOYMENT.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) ·
[Implementation plan & status](IMPLEMENTATION_PLAN.md)

## Known limitations
- **Live model:** verified with Llama 3.2 3B through Ollama only ([results](docs/PROVIDERS.md#live-results)). Groq, vision and speech are
  implemented but not verified live. The model plans once per request; tool results are not fed back for more planning.
- **The sandbox is a container, not a virtual machine**, and it has no network: projects with extra packages need them in the image.
- The Grafana dashboard's queries are checked against the exported metrics, but it has not been opened in a running Grafana.
- Retrieval still misses about 4 in 10 heavily reworded questions at rank 1 on our own small benchmark (60% recall@1, up from 27.5%;
  see [docs/RAG_MEMORY.md](docs/RAG_MEMORY.md)). BM25 runs in Python, not in the database.
- **Not implemented:** a distributed task queue (in-process worker pool instead), MLflow, browser automation,
  screen capture/desktop control, wake-word, charts in data analysis, OCR for scanned PDFs, file-writing tools, provider
  configuration from the UI (read-only; use environment variables), a dedicated "sessions" table (tokens are stateless).
- Other LangGraph agents from the original brief (Coding, Data Analyst, Research, Memory as separate graph nodes) are realised as
  deterministic tools plus the engine; only the RAG answer workflow is a LangGraph graph.
- A copied session token stays valid until it expires: there is no server-side revocation list.
- The router dataset is synthetic; ML numbers are indicative only and the PyTorch model underperforms the classical baseline.

## License
[MIT](LICENSE). To report a vulnerability, see [SECURITY.md](SECURITY.md).
