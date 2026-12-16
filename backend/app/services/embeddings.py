"""Embedding and re-ranking models. Everything runs locally on CPU (ONNX via fastembed); nothing is sent to an API.

`neural` (default): BAAI/bge-small-en-v1.5 embeddings + a MiniLM cross-encoder re-ranker.
`hashed`: deterministic feature hashing (no download, no semantics). Also the fallback when a model cannot be loaded.

Vectors from different models are not comparable, so every stored vector carries the `name` of its embedder.
"""
from __future__ import annotations

import logging
import threading
from typing import Protocol

from app.config import get_settings
from app.services import retrieval

log = logging.getLogger("jarvis.embeddings")
DIM = retrieval.DIM  # both embedders produce 384 dimensions, so they share one pgvector column


class Embedder(Protocol):
    name: str
    gate: float  # minimum cosine for a hit that has no lexical overlap and no re-ranker verdict

    def embed_docs(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


class HashedEmbedder:
    name = retrieval.HASHED_NAME
    gate = retrieval.SEM_GATE

    def embed_docs(self, texts: list[str]) -> list[list[float]]:
        return [retrieval.embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return retrieval.embed(text)


class NeuralEmbedder:
    gate = 0.65  # bge cosines are compressed: unrelated text reached 0.64 on the eval suite's dev split

    def __init__(self, model: str, cache_dir: str | None):
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model, cache_dir=cache_dir, threads=get_settings().model_threads)
        self.name = model.split("/")[-1]
        if len(self.embed_query("dimension check")) != DIM:
            raise ValueError(f"{model} does not produce {DIM}-dimensional vectors")

    def embed_docs(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._model.embed(texts, batch_size=16)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed(text))).tolist()


class Reranker:
    """Cross-encoder: reads query and passage together. Slower than cosine, so it only sees fused candidates."""

    def __init__(self, model: str, cache_dir: str | None):
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self._model = TextCrossEncoder(model, cache_dir=cache_dir, threads=get_settings().model_threads)
        self.name = model.split("/")[-1]

    def scores(self, query: str, texts: list[str]) -> list[float]:
        return [float(s) for s in self._model.rerank(query, texts, batch_size=16)]


_HASHED = HashedEmbedder()
_lock = threading.Lock()
_loaded: dict[tuple[str, str], object | None] = {}  # (kind, model) -> instance, or None after a failed load


def _load(kind: str, model: str, factory):
    key = (kind, model)
    if key in _loaded:
        return _loaded[key]
    with _lock:
        if key not in _loaded:
            try:
                _loaded[key] = factory(model, get_settings().model_cache_dir or None)
                log.info("loaded %s %s", kind, model)
            except Exception as e:  # offline, disk full, fastembed missing: degrade instead of breaking search
                log.warning("%s %s unavailable (%s); falling back", kind, model, type(e).__name__)
                _loaded[key] = None
    return _loaded[key]


def get_embedder() -> Embedder:
    s = get_settings()
    if s.embedder != "neural":
        return _HASHED
    return _load("embedder", s.embedding_model, NeuralEmbedder) or _HASHED


def get_reranker() -> Reranker | None:
    s = get_settings()
    if s.embedder != "neural" or not s.reranker_model:
        return None
    return _load("reranker", s.reranker_model, Reranker)


def is_degraded() -> bool:
    """True when neural embeddings are configured but the hashed fallback is answering."""
    return get_settings().embedder == "neural" and get_embedder() is _HASHED


def warm_up() -> None:
    """Load the models and LangGraph in the background so the first search or answer does not wait for them."""
    def load() -> None:
        describe()
        import app.agents.rag_graph  # noqa: F401

    if get_settings().embedder == "neural":
        threading.Thread(target=load, name="warm-models", daemon=True).start()


def ready() -> bool:
    """False while models are still loading. Never blocks."""
    s = get_settings()
    wanted = [("embedder", s.embedding_model)] + ([("reranker", s.reranker_model)] if s.reranker_model else [])
    return s.embedder != "neural" or all(k in _loaded for k in wanted)


def describe() -> dict:
    r = get_reranker()
    return {"embedder": get_embedder().name, "reranker": r.name if r else None, "degraded": is_degraded()}
