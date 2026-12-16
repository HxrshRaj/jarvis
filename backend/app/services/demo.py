"""Public demo (JARVIS_DEMO=true): one published login, a private copy of the sample data for every visitor.

Signing in with the demo credentials creates a fresh guest account, so visitors never see or damage each other's data.
Guest accounts and everything in them are deleted after a day. Quotas keep a free server and a free model key usable.
"""
from __future__ import annotations

import hashlib
import logging
import shutil
import threading
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_factory
from app.models import AuditEvent, Document, DocumentChunk, LLMUsage, Memory, Task, User, now
from app.services import knowledge

log = logging.getLogger("jarvis.demo")
EMAIL, PASSWORD = "demo@example.com", "try-jarvis-demo"  # public on purpose: shown in the UI and the README
DOMAIN = "@guest.invalid"  # reserved top-level domain: nobody can own such an address
TEMPLATE = "template" + DOMAIN
DATA = Path(__file__).resolve().parents[1] / "demo_data"
MEMORIES = ("I prefer short answers with the key number first.", "My current project is the Firefly lamp launch.")
MAX_AGE, MAX_GUESTS = timedelta(hours=24), 300
QUOTAS = {"tasks": (Task, 40), "documents": (Document, 8), "memories": (Memory, 30)}
MAX_UPLOAD = 200 * 1024  # indexing is CPU work, and a free server has a tenth of a core
_seed_lock = threading.Lock()


def is_guest(user: User) -> bool:
    return user.email.endswith(DOMAIN)


def matches(email: str, password: str) -> bool:
    return get_settings().demo and email == EMAIL and password == PASSWORD


def check_quota(db: Session, user: User, kind: str) -> None:
    if not is_guest(user):
        return
    model, limit = QUOTAS[kind]
    if db.scalar(select(func.count()).select_from(model).where(model.user_id == user.id)) >= limit:
        raise HTTPException(429, f"This demo account is limited to {limit} {kind}. Sign in to the demo again for a fresh one.")


def refuse_heavy(user: User) -> None:
    if is_guest(user):
        raise HTTPException(403, "Switched off in the public demo because the free server is too small for it. "
                                 "Recorded results are in the repository's documentation.")


def seed() -> None:
    """Index the sample documents once, in a template account that guests are copied from. Safe to call on every start."""
    if not get_settings().demo:
        return
    root = get_settings().workspace_root
    root.mkdir(parents=True, exist_ok=True)
    if not any(root.iterdir()):
        shutil.copytree(DATA / "workspace", root, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    with _seed_lock, session_factory()() as db:
        _delete_expired(db)
        user = db.scalar(select(User).where(User.email == TEMPLATE))
        if user is None:
            user = User(email=TEMPLATE, password_hash="!")  # "!" never matches a password
            db.add(user)
            db.commit()
        files = {f.name: f.read_bytes() for f in sorted((DATA / "documents").glob("*.md"))}
        stored = {d.filename: d for d in db.scalars(select(Document).where(Document.user_id == user.id))}
        for name, d in stored.items():  # the sample files changed in a newer release
            if hashlib.sha256(files.get(name, b"")).hexdigest() != d.sha256:
                db.delete(d)
        db.commit()
        for name, data in files.items():
            if name not in stored or hashlib.sha256(data).hexdigest() != stored[name].sha256:
                knowledge.ingest_document(db, user.id, name, data)
        if not db.scalar(select(func.count()).select_from(Memory).where(Memory.user_id == user.id)):
            for text in MEMORIES:
                knowledge.save_memory(db, user.id, text, "preference" if "prefer" in text else "project")
        db.commit()
    log.info("demo data ready")


def new_guest(db: Session) -> User:
    _delete_expired(db)
    guest = User(email=f"guest-{uuid.uuid4().hex[:12]}{DOMAIN}", password_hash="!")
    db.add(guest)
    db.flush()
    template = db.scalar(select(User.id).where(User.email == TEMPLATE))
    for d in db.scalars(select(Document).where(Document.user_id == template, Document.status == "indexed")).all():
        copy = _clone(d, user_id=guest.id)
        db.add(copy)
        db.flush()
        db.add_all([_clone(c, user_id=guest.id, document_id=copy.id) for c in d.chunks])
    db.add_all([_clone(m, user_id=guest.id) for m in db.scalars(select(Memory).where(Memory.user_id == template))])
    db.commit()
    return guest


def _clone(row, **changes):
    values = {c.key: getattr(row, c.key) for c in type(row).__mapper__.column_attrs if c.key not in ("id", "created_at", "updated_at")}
    return type(row)(**{**values, **changes})


def _delete_expired(db: Session) -> None:
    guests = User.email.like("guest-%" + DOMAIN)
    newest = select(User.id).where(guests).order_by(User.created_at.desc()).limit(MAX_GUESTS - 1).scalar_subquery()
    old = db.scalars(select(User.id).where(guests, (User.created_at < now() - MAX_AGE) | User.id.not_in(newest))).all()
    if not old:
        return
    for model in (AuditEvent, LLMUsage):  # not linked by foreign keys
        db.execute(delete(model).where(model.user_id.in_(old)))
    db.execute(delete(User).where(User.id.in_(old)))  # everything else is removed by ON DELETE CASCADE
    db.commit()
