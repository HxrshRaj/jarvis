"""Evaluation against the configured live model. Needs a real provider; never run by the test suite.

    JARVIS_LLM_PROVIDER=ollama python -m app.services.live_evals          # writes docs/eval-results/live-<provider>-<model>.json

Every case is scored by code (expected tools, expected facts, valid citations); no model grades another model.
"""
from __future__ import annotations

import json
import platform
import re
import sys
import time
from datetime import UTC, datetime

from app.agents.rag_graph import answer_with_citations
from app.config import ROOT, get_settings, resolve_llm
from app.llm import providers
from app.llm.providers import LLMError, get_provider
from app.services import evals
from app.services.embeddings import describe, get_embedder
from app.services.planner import PlanError, llm_plan, tool_plan, validate_plan
from app.tools.registry import get_registry

# What a correct answer must contain, for evals.RAG_QUESTIONS in order (case-insensitive regex).
FACTS = [r"1\.5|one and a half", r"sixteen|16", r"ninety|90", r"helpdesk|one hour|1 hour", r"march 14|14 march|14th", r"dana", r"laptop",
         r"buddy|access", r"two hundred|200", r"thirty|30", r"dutch oven|preheat|high temp", r"full disk|all laptops|yes",
         r"ten|10", r"supplier|sensor"]


def _planning(provider, reg, planner) -> dict:
    ok = args_ok = args_total = invalid = 0
    fails, times = [], []
    for req, tools, args in evals.TOOL_SELECTION:
        t0 = time.perf_counter()
        try:
            plan = planner(req, reg, provider)
            validate_plan(plan, reg)
            got = [s.tool for s in plan.steps]
        except (LLMError, PlanError) as e:
            plan, got = None, f"rejected: {e}"
            invalid += 1
        times.append(time.perf_counter() - t0)
        if got == tools:
            ok += 1
        else:
            fails.append({"request": req, "expected": tools, "got": got})
        if args:
            args_total += 1
            args_ok += bool(plan and plan.steps and all(
                plan.steps[0].args.get(k) == v or (k == "query" and v.lower() in str(plan.steps[0].args.get(k)).lower())
                for k, v in args.items()))
    n = len(evals.TOOL_SELECTION)
    return {"cases": n, "tool_selection_accuracy": round(ok / n, 4), "argument_accuracy": round(args_ok / args_total, 4),
            "rejected_by_validation": invalid, "median_seconds": round(sorted(times)[n // 2], 2), "failures": fails}


def _rag(provider) -> dict:
    embedder = get_embedder()
    cands = evals._candidates(evals.RAG_CORPUS, embedder)
    modes: dict[str, int] = {}
    right, fails, times = 0, [], []

    def ask(q: str) -> dict:
        hits = [{"text": evals.RAG_CORPUS[h.id], "filename": f"{h.id}.md", "page": None, "chunk_id": h.id, "document_id": h.id}
                for h in evals._search(q, cands, 5)]
        t0 = time.perf_counter()
        out = answer_with_citations(q, hits, provider)
        times.append(time.perf_counter() - t0)
        return out

    for (q, doc), fact in zip(evals.RAG_QUESTIONS, FACTS, strict=True):
        out = ask(q)
        modes[out["mode"]] = modes.get(out["mode"], 0) + 1
        good = out["mode"] == "llm" and bool(re.search(fact, out["answer"], re.I)) and any(c["document_id"] == doc for c in out["citations"])
        right += good
        if not good:
            fails.append({"question": q, "mode": out["mode"], "answer": out["answer"][:300], "notes": out["notes"]})
    # Force evidence that does not contain the answer: a grounded model must refuse instead of using what it knows.
    unrelated = [{"text": evals.RAG_CORPUS["recipes"], "filename": "recipes.md", "page": None, "chunk_id": "r", "document_id": "r"}]
    refusal_cases = ["what is the capital of France", "when does project falcon launch", "how many vacation days do I get"]
    refused = sum(answer_with_citations(q, unrelated, provider)["mode"] != "llm" for q in refusal_cases)
    n = len(FACTS)
    return {"questions": n, "correct_and_cited": round(right / n, 4), "answer_modes": modes,
            "refuses_when_sources_lack_answer": f"{refused}/{len(refusal_cases)}",
            "median_seconds": round(sorted(times)[n // 2], 2), "failures": fails}


def _streaming(provider) -> dict:
    t0, first, n = time.perf_counter(), None, 0
    for _ in provider.stream("You are a concise assistant.", "Explain in three sentences why the sky is blue."):
        first = first or time.perf_counter() - t0
        n += 1
    return {"seconds_to_first_token": round(first or 0, 2), "total_seconds": round(time.perf_counter() - t0, 2), "chunks": n}


def run() -> dict:
    s = get_settings()
    provider = get_provider()
    if not provider.is_real:
        sys.exit("No live provider configured. Set JARVIS_LLM_PROVIDER=ollama or groq (see docs/PROVIDERS.md).")
    usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}

    def count(row: dict) -> None:
        usage["calls"] += 1
        usage["prompt_tokens"] += row["prompt_tokens"]
        usage["completion_tokens"] += row["completion_tokens"]

    providers.usage_sink = count
    reg = get_registry()
    started = time.perf_counter()
    results = {"planning_native_tools": _planning(provider, reg, tool_plan), "planning_json": _planning(provider, reg, llm_plan),
               "rag_answers": _rag(provider), "streaming": _streaming(provider)}
    return {"date": datetime.now(UTC).isoformat(timespec="seconds"), "provider": s.llm_provider, "model": resolve_llm(s)[1],
            "machine": f"{platform.system()} {platform.machine()}", "retrieval": describe(),
            "total_seconds": round(time.perf_counter() - started, 1), "usage": usage, "results": results}


if __name__ == "__main__":
    out = run()
    slug = re.sub(r"[^a-z0-9.]+", "-", f"{out['provider']}-{out['model']}".lower())
    path = ROOT / "docs" / "eval-results" / f"live-{slug}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=1))
