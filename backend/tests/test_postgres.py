"""Runs against a real PostgreSQL + pgvector server when JARVIS_TEST_POSTGRES_URL is set (CI does this); skipped otherwise.

The database must be disposable: every test drops and recreates the `public` schema.
"""
import os

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app import db as dbmod
from app.db import Base
from tests.conftest import make_user
from tests.test_migrations import _cfg

URL = os.environ.get("JARVIS_TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="JARVIS_TEST_POSTGRES_URL is not set")
API = "/api/v1"


@pytest.fixture
def pg():
    eng = create_engine(URL, isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    yield eng
    eng.dispose()


def test_migration_converts_existing_json_vectors(pg):
    command.upgrade(_cfg(URL), "0001")
    vec = "[" + ",".join(["0.5"] * 384) + "]"
    with pg.connect() as c:
        c.execute(text("INSERT INTO users (id,email,password_hash,created_at) VALUES ('u','a@b.c','x',now())"))
        for i, e in (("m1", vec), ("m2", "null")):
            c.execute(text("INSERT INTO memories (id,user_id,kind,content,embedding,created_at,updated_at) "
                           "VALUES (:i,'u','fact','hello',:e,now(),now())"), {"i": i, "e": e})
    command.upgrade(_cfg(URL), "head")
    with pg.connect() as c:
        rows = dict(c.execute(text("SELECT id, vector_dims(embedding) FROM memories")).all())
        assert rows == {"m1": 384, "m2": None}
        diff = compare_metadata(MigrationContext.configure(c), Base.metadata)
    assert [d for d in diff if "hnsw" not in str(d)] == []
    command.downgrade(_cfg(URL), "base")


def test_document_search_uses_pgvector_and_isolates_users(pg, workspace):
    from app.main import create_app
    from app.services import knowledge
    from app.services.engine import engine

    command.upgrade(_cfg(URL), "head")
    dbmod.init_engine(URL)
    with TestClient(create_app()) as client:
        a, b = make_user(client, "a@example.com"), make_user(client, "b@example.com")
        for user, body in ((a, b"Project Falcon launches on March 14."), (b, b"Falcon is a secret of user B.")):
            assert client.post(f"{API}/documents", files={"file": ("f.md", body)}, headers=user).status_code == 201
        hits = client.post(f"{API}/documents/search", json={"query": "when does falcon launch"}, headers=a).json()["hits"]
        assert [h["text"] for h in hits] == ["Project Falcon launches on March 14."] and hits[0]["semantic"] > 0
        uid = client.get(f"{API}/auth/me", headers=a).json()["id"]
        with dbmod.session_factory()() as db:
            near = knowledge._pgvector_neighbours(db, uid, "falcon launch")
            assert list(near) == [hits[0]["chunk_id"]]
        client.post(f"{API}/memories", json={"content": "I am allergic to peanuts"}, headers=a)
        assert client.post(f"{API}/memories/search", json={"query": "peanuts"}, headers=a).json()["results"]
    engine.wait_idle(10)
