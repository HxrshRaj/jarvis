# JARVIS — Personal AI Operating System

[![CI](https://github.com/HxrshRaj/jarvis/actions/workflows/ci.yml/badge.svg)](https://github.com/HxrshRaj/jarvis/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

JARVIS turns plain-language requests into **planned, permission-checked and verified tasks**. It answers questions from your documents
with checked citations, runs tools only within strict limits, and asks before anything risky. Every part can run for free: open models,
free hosting, no credit card needed to run it on your own computer.

Inspired by the idea of a fictional assistant; **not** an official Marvel/Iron Man product. Author and owner: Harsh Raj.

<!-- live-demo -->
**Live demo:** not deployed yet. The setup is ready and takes about ten minutes: [free deployment guide](docs/DEPLOYMENT.md#free-live-demo).
<!-- /live-demo -->

## Try it
With the demo switched on, click **Try the demo** (or sign in as `demo@example.com` / `try-jarvis-demo`, public on purpose). You get a private
copy of sample data that is deleted after 24 hours. Then ask:
1. *search my documents for when Firefly goes on sale* → an answer with a source
2. *run the tests* → it stops and waits for your approval first
3. *what is the mean of 4, 8, 15, 16, 23, 42* → calculated by code, not guessed

## How it works
```mermaid
flowchart LR
  U([Browser]) -- "httpOnly cookie, SSE" --> N[Next.js UI<br/>Vercel]
  N -- "/api proxy" --> A[FastAPI<br/>Render]
  A --> E[Task engine]
  E --> P[Planner<br/>tool calls → JSON → rules]
  P <-. optional .-> L[LLM<br/>Groq / Ollama]
  P --> V{Validate<br/>+ approval}
  V -- approved --> T[Typed tools]
  T --> S[[Sandbox container<br/>no network, read-only]]
  T --> R[Hybrid search<br/>BM25 + vectors + re-ranker]
  R --> G[LangGraph answer<br/>citation check]
  G <-. optional .-> L
  E --> D[(PostgreSQL + pgvector<br/>Neon)]
  R --> D
  A -. traces, metrics .-> O[OpenTelemetry<br/>Prometheus / Grafana]
```
The model only *proposes* steps. Code validates them, asks for approval, runs them and checks the results. Details:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Features
| Area | What it does | Verified by |
|---|---|---|
| **Task engine** | route → bounded plan → validation → approval → execution → verification → report; cancel, retries, idempotency, resume after restart, audit trail. A failing command is never reported as success | backend tests, e2e |
| **Planning** | native LLM tool calls, then JSON plans, then rules; nothing invalid is ever run | live on Llama 3.2 3B |
| **Documents (RAG)** | PDF/text upload, BM25 + neural embeddings in pgvector, rank fusion, cross-encoder re-ranking, bounded LangGraph answer with verified citations, and "not in your documents" when evidence is missing | [benchmark](docs/RAG_MEMORY.md#retrieval-quality-before-and-after), live |
| **Streaming UI** | answers appear word by word over server-sent events; 11 pages, dark/light, mobile | e2e |
| **Tools** | list/read/search files, statistics, CSV analysis, task history, document and memory search, allowlisted commands (`git status/diff/log`; `pytest`, `npm test` after approval) | backend tests |
| **Sandbox** | approved test runs execute in a container: no network, read-only, non-root, CPU/memory/process limits; refused when there is no sandbox | hostile-code tests on real Docker |
| **Memory** | explicit saves only, refuses secrets, edit/delete/export, can be switched off | backend tests, e2e |
| **Security** | httpOnly cookie + CSRF protection, per-user, per-address and per-account limits (optionally shared in Redis), strict data isolation | backend tests, e2e |
| **Observability** | OpenTelemetry traces with latency, tokens and estimated cost per request; token-protected `/metrics`; [Grafana dashboard](ops/grafana-dashboard.json); structured logs | real export, real Prometheus parser |
| **Voice** | push-to-talk (released after each recording), speech-to-text and text-to-speech through providers, browser voice as fallback, mute/volume/stop; no continuous listening, no wake word | fakes only |
| **Look at This** | explicit screenshot upload to a vision model; validated, not stored, uncertainty shown | fakes only |
| **ML/DL experiment** | request router: rules vs scikit-learn vs PyTorch on a synthetic dataset; PyTorch did **not** beat the classical baseline | [docs/ML.md](docs/ML.md) |
| **Ops** | Alembic migrations, Docker Compose, GitHub Actions, Render + Vercel configuration | CI |

## Measured results
**Search quality** on 40 reworded test questions that were never used for tuning ([method](docs/RAG_MEMORY.md#retrieval-quality-before-and-after)):

| | recall@1 | recall@3 | recall@5 | MRR | Off-topic questions that wrongly returned something |
|---|---|---|---|---|---|
| Before: BM25 + hashed vectors | 27.5% | 40.0% | 45.0% | 0.342 | 3 of 10 |
| **After: neural + re-ranker** | **60.0%** | **65.0%** | **65.0%** | **0.625** | **0 of 10** |

**Live model**, Llama 3.2 3B on a laptop CPU ([details and raw output](docs/PROVIDERS.md#live-results)):

| | First run | Final |
|---|---|---|
| Document answers correct and correctly cited (14 questions) | 14.3% | **85.7%** |
| Right tool chosen (15 requests) | 73.3% | **80.0%** |
| Refuses when the documents lack the answer | 3 of 3 | 3 of 3 |

The final prompts were adjusted after seeing the first run's failures on these same questions, so expect somewhat lower results on new ones.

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
Add `JARVIS_DEMO=true` to `.env` for the one-click demo account. Otherwise create an account in the UI and try "run the tests" against the sample project in `workspace/`. Tools can only touch
`JARVIS_WORKSPACE_ROOT`. Without an LLM provider JARVIS runs in **offline mode** and says so; add a provider in
[docs/PROVIDERS.md](docs/PROVIDERS.md).

## Tests and results (this checkout)
| Suite | Command | Result |
|---|---|---|
| Backend (mocked providers) | `cd backend && python -m pytest -q` | 216 passed + 2 skipped (symlink and Linux-only tests) on Windows, including real PostgreSQL + pgvector, Redis and Docker sandbox |
| Frontend unit/component | `cd frontend && npm run lint && npm test` | 31 passed, `tsc` clean |
| Frontend build | `npm run build` | passes |
| End-to-end (Playwright, real Docker stack on Postgres) | `E2E_CHANNEL=chrome npx playwright test` | 11 passed |
| Deterministic evals | `python -m app.services.evals` | see [retrieval before/after](docs/RAG_MEMORY.md#retrieval-quality-before-and-after) and the Evaluation page |
| ML experiment | `python -m ml.train` | see [docs/ML.md](docs/ML.md) |

GitHub Actions (`.github/workflows/ci.yml`) runs backend tests, frontend lint/tests/build, and the Playwright suite against the real
Docker stack on every push (status: badge at the top). Mocked-provider tests are not integration tests of any real provider.

## Documentation
[Architecture](docs/ARCHITECTURE.md) · [Security & privacy](docs/SECURITY.md) · [Tools & permissions](docs/TOOLS.md) ·
[Memory & RAG](docs/RAG_MEMORY.md) · [ML & deep learning](docs/ML.md) · [Providers & voice/vision](docs/PROVIDERS.md) ·
[API](docs/API.md) · [Deployment & Docker](docs/DEPLOYMENT.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) ·
[Implementation plan & status](IMPLEMENTATION_PLAN.md)

## Known limitations
- **The free demo is slow after a pause.** In a local simulation of the free server (0.1 CPU, 512 MB) waking took 45 s, the first document
  search 27 s, later ones about 7 s. Once awake, one visitor at a time is comfortable; many at once are not.
- In the public demo, approved test runs execute in the backend container itself, because Render offers no Docker. Only the bundled sample
  project can run there.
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
