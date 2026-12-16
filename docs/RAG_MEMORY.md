# Memory & RAG

## Separation of state
Conversation history (`messages`) ≠ long-term memory (`memories`) ≠ documents (`documents`/`document_chunks`) ≠ temporary task
state. Deleting a conversation never deletes memories, and chatting never creates memories: only an explicit save does.

## Memory
- API: `GET/POST /memories`, `PATCH/DELETE /memories/{id}`, `GET /memories-export`, `POST /memories/search`, `GET/PUT /settings/memory`.
- From chat: "remember that …" plans a `save_memory` step that **requires approval**.
- Secret-shaped content (passwords, API keys, tokens, private keys, SSN/card shapes) is refused at plan time, in the API and in the tool.
- Disable switch: when off, saving is refused (409), search returns nothing, existing items stay visible/deletable.
- Retrieval is the same hybrid ranker as documents, scoped to the user. The old known miss ("do I have any food allergies" did
  not retrieve "I am allergic to peanuts") is fixed by the neural embedder and covered by a test.

## Documents
- Upload PDF/TXT/MD/CSV/LOG/RST (≤5 MB). Text is extracted with `pypdf` (scanned PDFs need OCR: not implemented), chunked
  (~800 chars, paragraph-aware, overlap), embedded, stored. Duplicates (same SHA-256) are refused per user. Ingestion is
  synchronous (fast for this size) and recorded as `status`/`error`.
- Re-index re-chunks stored text (page numbers are only known at upload). Delete removes chunks.

## Search pipeline (`services/retrieval.py`, `services/embeddings.py`)
1. **Lexical:** BM25 over the user's chunks (in Python).
2. **Dense:** `BAAI/bge-small-en-v1.5` (384 dimensions, ONNX on CPU through fastembed). On PostgreSQL the vectors live in a
   pgvector column with an HNSW index and the database computes the distances. On SQLite they are JSON arrays ranked in Python.
3. **Fusion:** reciprocal-rank fusion of both lists; the best 20 go on.
4. **Re-ranking:** the cross-encoder `ms-marco-MiniLM-L-6-v2` scores each candidate. The final order fuses its ranking with the
   embedding ranking, because the small cross-encoder is weak on loose paraphrases.
5. **Relevance gate:** a passage neither model finds relevant is dropped, so off-topic questions return nothing.

Everything runs locally; no text is sent to an embedding API. `JARVIS_EMBEDDER=hashed` selects the old deterministic hashed
embeddings, which are also the automatic fallback when the models cannot be loaded. Each vector stores the name of its model:
vectors from different models are never compared, and old rows are re-embedded the first time they are searched.

## Answers with citations (LangGraph, `app/agents/rag_graph.py`)
`gate → draft → verify → (retry once) → extractive fallback`
- No retrieved evidence → says so, **never calls the model**, never answers from general knowledge.
- Real provider: draft with numbered sources; `verify_citations` requires at least one `[n]` and every `n` to exist; invalid →
  one retry with feedback → extractive excerpts. `NOT_IN_SOURCES` is honoured.
- No provider: verbatim excerpts with citations, labelled "not a generated answer".
- Evidence vs. general knowledge is separated: the answer node only sees retrieved passages.
- Verified limits: citation *validity* is checked, not whether each sentence is entailed by its source.

## Retrieval quality: before and after
Measured by `python -m app.services.evals` on `backend/evals_data/retrieval.json`: 40 short passages with many near-duplicates,
40 test questions that avoid the passages' wording, and 10 off-topic questions.

| Stage | recall@1 | recall@3 | recall@5 | MRR | Off-topic questions returning something |
|---|---|---|---|---|---|
| BM25 only | 25.0% | 40.0% | 45.0% | 0.332 | 2 / 10 |
| **Before:** BM25 + hashed embeddings | 27.5% | 40.0% | 45.0% | 0.342 | 3 / 10 |
| BM25 + neural embeddings | 50.0% | 62.5% | 65.0% | 0.563 | 2 / 10 |
| **After:** neural + re-ranker + gate | **60.0%** | **65.0%** | **65.0%** | **0.625** | **0 / 10** |

Memory top-1 on the older 6-question set went from 83.3% to 100%. The older 14-question document set was already at 100% and stays there.

How to read this honestly:
- The thresholds and the fusion rule were chosen on 15 separate dev questions. The test questions were not used for tuning.
- The same author wrote the questions and the system, and the set is small. It is a regression guard, not a public benchmark.
- Most remaining misses come from the gate: it prefers returning nothing over returning something doubtful.
- On the dev split, `bge-reranker-base` was slightly better (MRR 0.88 vs 0.86 before gating) but took about 1.4 s per query
  instead of 0.15 s and needs about 1 GB, so the small model is the default.
