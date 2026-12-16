"""Neural retrieval. Tests using the `neural` fixture load the real ONNX models (downloaded once, then cached)."""
import pytest
from sqlalchemy import select

from app import db as dbmod
from app.config import get_settings
from app.models import DocumentChunk, Memory
from app.services import embeddings, evals, knowledge
from app.services.retrieval import Candidate, hybrid_search

API = "/api/v1"


class FakeEmbedder:
    """Maps words to fixed axes so 'dense' similarity is predictable without a model."""
    name, gate = "fake-embedder", 0.5
    axes = {"allergies": 0, "allergic": 0, "peanuts": 0, "database": 1, "postgresql": 1}

    def embed_query(self, text):
        v = [0.0] * embeddings.DIM
        for w in text.lower().replace("?", "").split():
            v[self.axes.get(w, 5)] += 1.0
        n = sum(x * x for x in v) ** 0.5 or 1.0
        return [x / n for x in v]

    def embed_docs(self, texts):
        return [self.embed_query(t) for t in texts]


class FakeReranker:
    name = "fake-reranker"

    def __init__(self, table):
        self.table, self.seen = table, []

    def scores(self, query, texts):
        self.seen = texts
        return [self.table[t] for t in texts]


@pytest.fixture
def neural(monkeypatch):
    monkeypatch.setattr(get_settings(), "embedder", "neural")
    if embeddings.is_degraded() or embeddings.get_reranker() is None:
        pytest.skip("neural models could not be loaded (offline?)")


def test_reranker_reorders_and_gates_irrelevant_candidates():
    docs = [Candidate("a", "alpha shared", None), Candidate("b", "beta shared", None), Candidate("c", "gamma shared", None)]
    rr = FakeReranker({"alpha shared": 1.0, "beta shared": 5.0, "gamma shared": -11.0})
    hits = hybrid_search("shared", docs, 5, reranker=rr)
    assert [h.id for h in hits] == ["b", "a"]  # c scored below the gate and is dropped
    assert hits[0].rerank == 5.0 and len(rr.seen) == 3


def test_candidates_without_comparable_vectors_still_match_lexically():
    docs = [Candidate("old", "postgresql tuning notes", None), Candidate("x", "gardening", None)]
    assert [h.id for h in hybrid_search("postgresql", docs, 5, embedder=FakeEmbedder())] == ["old"]


def test_model_load_failure_falls_back_to_hashed(monkeypatch):
    def broken(*_):
        raise OSError("no network")

    monkeypatch.setattr(get_settings(), "embedder", "neural")
    monkeypatch.setattr(embeddings, "_loaded", {})
    monkeypatch.setattr(embeddings, "NeuralEmbedder", broken)
    monkeypatch.setattr(embeddings, "Reranker", broken)
    assert embeddings.get_embedder().name == "hashed-ngram-384" and embeddings.is_degraded()
    assert embeddings.describe() == {"embedder": "hashed-ngram-384", "reranker": None, "degraded": True}


def test_vectors_from_another_model_are_reembedded_on_search(client, auth, monkeypatch):
    monkeypatch.setattr(get_settings(), "embedder", "hashed")
    client.post(f"{API}/memories", json={"content": "I am allergic to peanuts"}, headers=auth)
    with dbmod.session_factory()() as db:
        assert db.scalar(select(Memory)).embedding_model == "hashed-ngram-384"
    monkeypatch.setattr(knowledge, "get_embedder", lambda: FakeEmbedder())
    found = client.post(f"{API}/memories/search", json={"query": "any allergies"}, headers=auth).json()["results"]
    assert found and "peanuts" in found[0]["content"]
    with dbmod.session_factory()() as db:
        assert db.scalar(select(Memory)).embedding_model == "fake-embedder"


def test_degraded_mode_never_overwrites_neural_vectors(client, auth, monkeypatch):
    monkeypatch.setattr(get_settings(), "embedder", "hashed")
    client.post(f"{API}/documents", files={"file": ("a.md", b"Falcon launches in March.")}, headers=auth)
    with dbmod.session_factory()() as db:
        db.scalar(select(DocumentChunk)).embedding_model = "bge-small-en-v1.5"
        db.commit()
    monkeypatch.setattr(knowledge, "is_degraded", lambda: True)
    hits = client.post(f"{API}/documents/search", json={"query": "falcon"}, headers=auth).json()["hits"]
    assert hits and hits[0]["semantic"] == 0  # lexical only: hashed and neural vectors are never compared
    with dbmod.session_factory()() as db:
        assert db.scalar(select(DocumentChunk)).embedding_model == "bge-small-en-v1.5"


def test_ranking_metrics():
    m = evals._ranking_metrics([["a", "b"], ["b", "a"], ["x"]], ["a", "a", "a"])
    assert m["recall_at_1"] == round(1 / 3, 4) and m["recall_at_3"] == round(2 / 3, 4) and m["mrr"] == 0.5


def test_benchmark_data_is_sound():
    import json

    d = json.loads(evals.BENCHMARK_FILE.read_text(encoding="utf-8"))
    assert {a for _, a in d["dev"] + d["test"]} <= set(d["passages"])
    assert not {q for q, _ in d["dev"]} & {q for q, _ in d["test"]}


def test_neural_search_bridges_the_known_paraphrase_gap(client, auth, neural):
    for c in evals.MEMORIES.values():
        client.post(f"{API}/memories", json={"content": c}, headers=auth)
    found = client.post(f"{API}/memories/search", json={"query": "do I have any food allergies"}, headers=auth).json()["results"]
    assert found and found[0]["content"] == "I am allergic to peanuts"


def test_neural_pipeline_beats_the_hashed_baseline(neural):
    r = evals.retrieval_benchmark()
    before, after = r["stages"]["hashed_hybrid"], r["stages"][r["active"]]
    assert r["active"] == "neural_hybrid_reranked"
    assert after["recall_at_1"] > before["recall_at_1"] + 0.1 and after["mrr"] > before["mrr"] + 0.1


def test_readiness_reports_model_loading_without_blocking(client, monkeypatch):
    assert client.get("/health/ready").json()["search_models_loaded"] is True  # hashed: nothing to load
    monkeypatch.setattr(get_settings(), "embedder", "neural")
    monkeypatch.setattr(embeddings, "_loaded", {})
    r = client.get("/health/ready")
    assert r.status_code == 200 and r.json()["search_models_loaded"] is False
    assert embeddings._loaded == {}  # asking for readiness does not trigger a load
