"""Local retrieval primitives: hashing embeddings, chunking, BM25, reciprocal-rank fusion and re-ranking.

`embed()` here is the *feature-hashed bag-of-ngrams* fallback (deterministic, offline, no model download). It captures
lexical overlap/near-matches, NOT deep semantics. Neural embeddings and the cross-encoder live in `embeddings.py` and
are passed in to `hybrid_search`.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass

DIM = 384
HASHED_NAME = "hashed-ngram-384"
SEM_GATE = 0.15  # min cosine to return a hit with zero lexical overlap (0.10 was tried: it degraded RAG ranking)
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "of", "and", "or", "to", "in", "is", "are", "was", "it", "for", "on", "with", "as", "that",
         "this", "by", "be", "at", "from", "what", "which", "who", "how", "do", "does", "my", "me", "i"}


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


def _stem(t: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if len(t) > len(suf) + 2 and t.endswith(suf):
            return t[: -len(suf)]
    return t


def embed(text: str) -> list[float]:
    """Signed feature hashing over stemmed unigrams, bigrams and character trigrams, L2-normalised."""
    toks = [_stem(t) for t in tokenize(text)]
    feats: Counter[str] = Counter()
    for t in toks:
        feats["u:" + t] += 1.0
        if len(t) >= 6:
            feats["p:" + t[:5]] += 0.6  # shared prefix links inflections like allergies/allergic
        padded = f"#{t}#"
        for i in range(len(padded) - 2):
            feats["c:" + padded[i : i + 3]] += 0.3
    for a, b in zip(toks, toks[1:]):
        feats[f"b:{a}_{b}"] += 0.7
    vec = [0.0] * DIM
    for f, w in feats.items():
        h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
        vec[h % DIM] += w if (h >> 40) & 1 else -w
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def chunk_text(text: str, target: int = 800, overlap: int = 120) -> list[str]:
    """Paragraph-aware chunking with character overlap. Never returns empty chunks."""
    text = re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n")).strip()
    if not text:
        return []
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    cur = ""
    for p in paras:
        while len(p) > target:  # hard-split oversized paragraphs on whitespace
            cut = p.rfind(" ", 0, target)
            cut = cut if cut > target // 2 else target
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(p[:cut].strip())
            p = p[max(cut - overlap, 1):].strip()  # overlap keeps context across the cut
        if len(cur) + len(p) + 2 <= target:
            cur = f"{cur}\n\n{p}".strip()
        else:
            if cur:
                chunks.append(cur)
            cur = p
    if cur:
        chunks.append(cur)
    return [c for c in chunks if c]


@dataclass
class Candidate:
    id: str
    text: str
    embedding: list[float] | None  # None: no vector comparable with the active embedder (lexical matching only)


def bm25_scores(query: str, docs: list[Candidate], k1: float = 1.5, b: float = 0.75) -> dict[str, float]:
    q = [_stem(t) for t in tokenize(query)]
    toks = {d.id: [_stem(t) for t in tokenize(d.text)] for d in docs}
    n = len(docs) or 1
    avg = (sum(len(t) for t in toks.values()) / n) or 1.0
    df = Counter()
    for t in toks.values():
        df.update(set(t))
    out: dict[str, float] = {}
    for d in docs:
        tf = Counter(toks[d.id])
        s = 0.0
        for term in set(q):
            if tf[term]:
                idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
                s += idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * len(toks[d.id]) / avg))
        out[d.id] = s
    return out


@dataclass
class Hit:
    id: str
    score: float
    lexical: float
    semantic: float
    rerank: float | None = None  # cross-encoder logit when a re-ranker ran


RERANK_POOL = 20  # fused candidates shown to the cross-encoder
# A re-ranked passage is kept if the cross-encoder OR the embedding finds it relevant. Both chosen on the eval dev split.
RERANK_GATE = -10.0  # cross-encoder logit
RERANK_SEM_GATE = 0.66  # cosine


def hybrid_search(query: str, docs: list[Candidate], k: int = 5, min_lexical: float = 0.0, *, embedder=None,
                  dense: dict[str, float] | None = None, reranker=None) -> list[Hit]:
    """BM25 + dense vectors, fused with reciprocal-rank fusion, optionally re-ranked by a cross-encoder.

    `embedder=None` means the hashed fallback. `dense` supplies cosines already computed by pgvector. A hit needs some
    lexical, semantic or re-ranker evidence; otherwise it is dropped, so out-of-scope questions return nothing.
    """
    if not docs or not tokenize(query):
        return []
    lex = bm25_scores(query, docs)
    if dense is None:
        qv = embedder.embed_query(query) if embedder else embed(query)
        dense = {d.id: cosine(qv, d.embedding) for d in docs if d.embedding}
    sem = {d.id: dense.get(d.id, 0.0) for d in docs}
    gate = embedder.gate if embedder else SEM_GATE
    r_lex = {i: r for r, i in enumerate(sorted(lex, key=lex.get, reverse=True), 1)}
    r_sem = {i: r for r, i in enumerate(sorted(sem, key=sem.get, reverse=True), 1)}
    hits = []
    for d in docs:
        # With a re-ranker the cross-encoder decides relevance, so every fused candidate is allowed through to it.
        if reranker is None and lex[d.id] <= min_lexical and sem[d.id] < gate:
            continue
        rrf = 1 / (60 + r_lex[d.id]) + 1 / (60 + r_sem[d.id])
        hits.append(Hit(d.id, rrf, lex[d.id], sem[d.id]))
    hits.sort(key=lambda h: h.score, reverse=True)
    if reranker is None:
        return hits[:k]
    text = {d.id: d.text for d in docs}
    pool = hits[:RERANK_POOL]
    for h, score in zip(pool, reranker.scores(query, [text[h.id] for h in pool])):
        h.rerank = score
    # The small cross-encoder is strong on literal questions but weak on loose paraphrases, where the embedding is better,
    # so the final order fuses both rankings. On the dev split this beat either one alone (docs/RAG_MEMORY.md).
    by_ce = {h.id: r for r, h in enumerate(sorted(pool, key=lambda h: h.rerank, reverse=True), 1)}
    by_sem = {h.id: r for r, h in enumerate(sorted(pool, key=lambda h: h.semantic, reverse=True), 1)}
    for h in pool:
        h.score = 1 / (60 + by_ce[h.id]) + 1 / (60 + by_sem[h.id])
    pool = [h for h in pool if h.rerank >= RERANK_GATE or h.semantic >= RERANK_SEM_GATE]
    pool.sort(key=lambda h: (h.score, h.rerank), reverse=True)
    return pool[:k]
