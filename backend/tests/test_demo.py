"""Public demo mode: private guest copies, quotas, expiry, and closed sign-up."""
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.config import Settings, get_settings
from app.db import session_factory
from app.models import AuditEvent, Document, DocumentChunk, Memory, User, now
from app.services import demo
from tests.conftest import submit, wait_for

API = "/api/v1"
LOGIN = {"email": demo.EMAIL, "password": demo.PASSWORD}


@pytest.fixture
def demo_on(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "demo", True)
    monkeypatch.setattr(get_settings(), "allow_registration", False)
    demo.seed()
    return client


def guest(client):
    r = client.post(f"{API}/auth/login", json=LOGIN)
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_demo_is_off_by_default(client):
    assert client.post(f"{API}/auth/login", json=LOGIN).status_code == 401
    assert client.get(f"{API}/auth/options").json() == {"registration": True, "demo": None}


def test_sign_in_options_and_closed_registration(demo_on):
    assert demo_on.get(f"{API}/auth/options").json() == {"registration": False, "demo": LOGIN}
    assert demo_on.post(f"{API}/auth/register", json={"email": "x@example.com", "password": "correct-horse-battery"}).status_code == 403


def test_reserved_addresses_cannot_register(client):
    for email in (demo.EMAIL, "template@guest.invalid"):
        assert client.post(f"{API}/auth/register", json={"email": email, "password": "correct-horse-battery"}).status_code == 422


def test_template_account_cannot_be_signed_into(demo_on):
    for password in ("!", "!!!!!!!!!!", demo.PASSWORD):
        assert demo_on.post(f"{API}/auth/login", json={"email": demo.TEMPLATE, "password": password}).status_code in (401, 422)


def test_visitors_get_private_copies_that_answer_questions(demo_on):
    a, b = guest(demo_on), guest(demo_on)
    docs = demo_on.get(f"{API}/documents", headers=a).json()
    assert {d["filename"] for d in docs["items"]} == {"returns-policy.md", "product-launch-plan.md", "on-call-guide.md"}
    t = wait_for(demo_on, a, submit(demo_on, a, "search my documents for Firefly sale price"), ("succeeded", "failed"))
    assert t["status"] == "succeeded" and "2,499" in t["summary"]

    for d in docs["items"]:  # one visitor deleting everything does not affect the next one
        assert demo_on.delete(f"{API}/documents/{d['id']}", headers=a).status_code in (200, 204)
    assert demo_on.get(f"{API}/documents", headers=b).json()["total"] == 3
    assert demo_on.get(f"{API}/tasks/{t['id']}", headers=b).status_code == 404
    assert len(demo_on.get(f"{API}/memories", headers=b).json()["items"]) == len(demo.MEMORIES)


def test_seeding_is_idempotent_and_replaces_changed_samples(demo_on):
    def count(m):
        with session_factory()() as db:
            return db.scalar(select(func.count()).select_from(m))

    before = count(Document), count(DocumentChunk), count(Memory), count(User)
    demo.seed()
    assert (count(Document), count(DocumentChunk), count(Memory), count(User)) == before
    with session_factory()() as db:
        db.scalars(select(Document)).first().sha256 = "0" * 64
        db.commit()
    demo.seed()
    assert (count(Document), count(DocumentChunk), count(Memory), count(User)) == before


def test_sample_workspace_is_created_but_never_overwritten(demo_on, workspace):
    assert (workspace / "test_calc.py").exists()
    (workspace / "calc.py").write_text("mine")
    demo.seed()
    assert (workspace / "calc.py").read_text() == "mine"


def test_quotas_and_heavy_features(demo_on, monkeypatch):
    h = guest(demo_on)
    monkeypatch.setitem(demo.QUOTAS, "documents", (Document, 4))
    up = lambda name, data: demo_on.post(f"{API}/documents", headers=h, files={"file": (name, data, "text/plain")})  # noqa: E731
    assert up("big.txt", b"x" * (demo.MAX_UPLOAD + 1)).status_code == 413
    assert up("a.txt", b"hello there").status_code == 201
    assert up("b.txt", b"hello again").status_code == 429
    monkeypatch.setitem(demo.QUOTAS, "memories", (Memory, len(demo.MEMORIES)))
    assert demo_on.post(f"{API}/memories", headers=h, json={"content": "one more", "kind": "fact"}).status_code == 429
    assert demo_on.post(f"{API}/evals/run", headers=h).status_code == 403


def test_old_guests_and_all_their_data_are_deleted(demo_on):
    h = guest(demo_on)
    gid = demo_on.get(f"{API}/auth/me", headers=h).json()["id"]
    with session_factory()() as db:
        db.get(User, gid).created_at = now() - timedelta(hours=25)
        db.commit()
    guest(demo_on)
    with session_factory()() as db:
        assert db.get(User, gid) is None
        for model in (Document, DocumentChunk, Memory, AuditEvent):
            assert db.scalar(select(func.count()).select_from(model).where(model.user_id == gid)) == 0
    assert demo_on.get(f"{API}/auth/me", headers=h).status_code == 401


def test_guest_count_is_capped_without_touching_real_users(demo_on, monkeypatch):
    with session_factory()() as db:
        db.add(User(email="owner@example.com", password_hash="!", created_at=now() - timedelta(days=400)))
        db.commit()
    monkeypatch.setattr(demo, "MAX_GUESTS", 2)
    for _ in range(4):
        guest(demo_on)
    with session_factory()() as db:
        emails = db.scalars(select(User.email)).all()
    assert sum(e.startswith("guest-") for e in emails) == 2 and {"owner@example.com", demo.TEMPLATE} <= set(emails)


@pytest.mark.parametrize("url", ["postgres://u:p@h/db?sslmode=require", "postgresql://u:p@h/db?sslmode=require"])
def test_provider_database_urls_are_accepted(url):
    assert Settings(database_url=url).database_url == "postgresql+psycopg://u:p@h/db?sslmode=require"
