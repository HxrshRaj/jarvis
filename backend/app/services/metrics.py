"""Tiny dependency-free Prometheus exposition + LLM usage persistence.

Counters are in-process (reset on restart, per worker). These are MEASURED request stats, not SLOs.
"""
from __future__ import annotations

import threading
from bisect import bisect_left
from collections import defaultdict

from sqlalchemy import func, select

from app.config import get_settings
from app.db import session_factory
from app.models import LLMUsage, Task

_lock = threading.Lock()


class Counter:
    def __init__(self, name: str, help_: str, labels: tuple[str, ...]):
        self.name, self.help, self.labels = name, help_, labels
        self.values: dict[tuple, float] = defaultdict(float)

    def inc(self, *labels, by: float = 1) -> None:
        with _lock:
            self.values[tuple(map(str, labels))] += by

    def lines(self) -> list[str]:
        out = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} counter"]
        return out + [f"{self.name}{_labels(self.labels, k)} {_num(v)}" for k, v in sorted(self.values.items())]


class Histogram:
    def __init__(self, name: str, help_: str, labels: tuple[str, ...], buckets: tuple[float, ...]):
        self.name, self.help, self.labels, self.buckets = name, help_, labels, buckets
        self.values: dict[tuple, list] = {}

    def observe(self, seconds: float, *labels) -> None:
        with _lock:
            counts, total = self.values.setdefault(tuple(map(str, labels)), [[0] * (len(self.buckets) + 1), [0.0]])
            counts[bisect_left(self.buckets, seconds)] += 1
            total[0] += seconds

    def lines(self) -> list[str]:
        out = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} histogram"]
        for key, (counts, total) in sorted(self.values.items()):
            running = 0
            for le, n in zip([*map(str, self.buckets), "+Inf"], counts):
                running += n
                out.append(f"{self.name}_bucket{_labels((*self.labels, 'le'), (*key, le))} {running}")
            out.append(f"{self.name}_sum{_labels(self.labels, key)} {total[0]:.6f}")
            out.append(f"{self.name}_count{_labels(self.labels, key)} {running}")
        return out


def _labels(names: tuple[str, ...], values: tuple) -> str:
    def esc(v) -> str:
        return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    return "{" + ",".join(f'{n}="{esc(v)}"' for n, v in zip(names, values)) + "}" if names else ""


def _num(v: float) -> str:
    return str(int(v)) if v == int(v) else f"{v:.9f}"


REQUESTS = Counter("jarvis_http_requests_total", "HTTP requests by route and status", ("method", "route", "status"))
REQUEST_SECONDS = Histogram("jarvis_http_request_seconds", "HTTP latency by route (streams excluded)", ("route",),
                            (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10))
LLM_REQUESTS = Counter("jarvis_llm_requests_total", "Model calls by outcome", ("provider", "model", "purpose", "outcome"))
LLM_SECONDS = Histogram("jarvis_llm_request_seconds", "Model call latency", ("provider", "model"),
                        (0.25, 0.5, 1, 2, 4, 8, 15, 30, 60, 120))
LLM_TOKENS = Counter("jarvis_llm_tokens_total", "Tokens reported by the provider", ("provider", "model", "type"))
LLM_COST = Counter("jarvis_llm_estimated_cost_usd_total", "Estimated cost from configured prices", ("provider", "model"))
TOOL_RUNS = Counter("jarvis_tool_runs_total", "Tool executions by outcome", ("tool", "outcome"))
_ALL = (REQUESTS, REQUEST_SECONDS, LLM_REQUESTS, LLM_SECONDS, LLM_TOKENS, LLM_COST, TOOL_RUNS)


def observe_request(method: str, path: str, status: int, seconds: float) -> None:
    REQUESTS.inc(method, path, status)
    if not path.endswith("/events"):  # a stream stays open for as long as its task runs; that is not latency
        REQUEST_SECONDS.observe(seconds, path)


def estimate_cost(prompt_tokens: int, completion_tokens: int) -> float | None:
    """USD estimate, or None when no prices are configured."""
    s = get_settings()
    if s.price_prompt_per_mtok <= 0 and s.price_completion_per_mtok <= 0:
        return None
    return (prompt_tokens * s.price_prompt_per_mtok + completion_tokens * s.price_completion_per_mtok) / 1e6


def install_usage_sink() -> None:
    from app.llm import providers

    def sink(row: dict) -> None:
        with session_factory()() as db:
            db.add(LLMUsage(**row))
            db.commit()

    providers.usage_sink = sink


def render() -> str:
    with _lock:
        lines = [line for m in _ALL for line in m.lines()]
    lines += ["# HELP jarvis_tasks Tasks by status", "# TYPE jarvis_tasks gauge"]
    try:
        with session_factory()() as db:
            for status, n in db.execute(select(Task.status, func.count()).group_by(Task.status)).all():
                lines.append(f'jarvis_tasks{{status="{status}"}} {n}')
    except Exception:
        lines.append("# task counts unavailable")
    return "\n".join(lines) + "\n"
