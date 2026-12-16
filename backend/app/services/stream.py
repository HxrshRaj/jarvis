"""Live text of answers that are still being generated, for the SSE endpoint.

In-process and short-lived by design: the finished answer is stored in the database, so a client that misses tokens (or is
connected to another replica) still gets the complete result from the next task snapshot.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class Live:
    epoch: int  # increases whenever earlier text is withdrawn (a new draft starts)
    kind: str  # "answer", or "draft" for text whose citations have not been verified yet
    text: str


_lock = threading.Lock()
_live: dict[str, Live] = {}


def start(task_id: str, kind: str) -> None:
    with _lock:
        prev = _live.get(task_id)
        _live[task_id] = Live(prev.epoch + 1 if prev else 1, kind, "")


def push(task_id: str, delta: str) -> None:
    with _lock:
        cur = _live.get(task_id)
        if cur:
            _live[task_id] = Live(cur.epoch, cur.kind, cur.text + delta)


def get(task_id: str) -> Live | None:
    return _live.get(task_id)


def finish(task_id: str) -> None:
    with _lock:
        _live.pop(task_id, None)
