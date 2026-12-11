"""Phase 10 hardening: startup config, cache headers, health, and database-level audit immutability."""
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.database import enable_sqlite_pragmas
from app.core.config import Settings, validate_settings
from tests.test_migrations import _alembic


def test_database_url_has_no_default_credentials(monkeypatch):
    monkeypatch.delenv("SWP_DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_startup_refuses_short_jwt_secret():
    s = Settings(_env_file=None, database_url="sqlite://", jwt_secret="too-short")
    with pytest.raises(RuntimeError, match="SWP_JWT_SECRET"):
        validate_settings(s)


def test_startup_accepts_valid_settings():
    s = Settings(_env_file=None, database_url="sqlite://", jwt_secret="x" * 32)
    validate_settings(s)  # no exception


@pytest.mark.parametrize("secret", ["change-me-to-64-hex-chars-change-me-to-64",
                                    "CHANGEME" * 5, "placeholder-placeholder-placeholder-1"])
def test_startup_refuses_placeholder_jwt_secret(secret):
    s = Settings(_env_file=None, database_url="sqlite://", jwt_secret=secret)
    with pytest.raises(RuntimeError, match="placeholder"):
        validate_settings(s)


def test_startup_refuses_placeholder_database_password():
    s = Settings(_env_file=None, database_url="postgresql+psycopg://swp:change-me@db:5432/swp", jwt_secret="x" * 32)
    with pytest.raises(RuntimeError, match="placeholder"):
        validate_settings(s)


def test_migrations_refuse_a_placeholder_database_password():
    import os
    import subprocess
    import sys

    from tests.test_migrations import ROOT
    env = {**os.environ, "SWP_DATABASE_URL": "postgresql+psycopg://swp:change-me@db:5432/swp"}
    env.pop("SWP_JWT_SECRET", None)  # migrations need the database, not the token secret
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head", "--sql"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "placeholder" in (r.stdout + r.stderr)


def test_api_responses_are_not_cached(client):
    r = client.get("/api/health")
    assert r.headers["cache-control"] == "no-store"


def test_health_checks_the_database(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": "ok"}


def test_audit_table_rejects_raw_sql_update_and_delete(tmp_path):
    """The ORM guard is bypassable by raw SQL; the migration adds a database-level guard too."""
    url = f"sqlite:///{tmp_path / 'audit.db'}"
    _alembic(url, "upgrade", "head")
    engine = create_engine(url)
    with Session(engine) as s:
        record_audit(s, action="x", object_type="t", object_id="1")
        s.commit()
    with engine.begin() as conn:
        with pytest.raises(DatabaseError):
            conn.execute(text("UPDATE audit_events SET action = 'tampered'"))
    with engine.begin() as conn:
        with pytest.raises(DatabaseError):
            conn.execute(text("DELETE FROM audit_events"))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT action FROM audit_events")).scalars().all() == ["x"]


def test_error_responses_under_api_are_not_cached(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.main import create_app

    app = create_app()

    @app.get("/api/boom")
    def boom():
        raise RuntimeError("boom")

    from app.core.database import get_session

    app.dependency_overrides[get_session] = lambda: iter([db])
    r = TestClient(app, raise_server_exceptions=False).get("/api/boom")
    assert r.status_code == 500
    assert r.headers["cache-control"] == "no-store"
    assert "boom" not in r.text


def test_audit_table_rejects_insert_or_replace_rewrite(tmp_path):
    """REPLACE deletes the old row; without recursive_triggers the DELETE guard never fires."""
    url = f"sqlite:///{tmp_path / 'audit2.db'}"
    _alembic(url, "upgrade", "head")
    engine = create_engine(url)
    enable_sqlite_pragmas(engine)
    with Session(engine) as s:
        e = record_audit(s, action="x", object_type="t", object_id="1")
        s.commit()
        seq, row_id = e.seq, e.id
    with engine.begin() as conn:
        with pytest.raises(DatabaseError, match="append-only"):
            conn.execute(text("INSERT OR REPLACE INTO audit_events (id, seq, occurred_at, created_at, action, object_type, "
                              "object_id, source, prev_hash, hash) VALUES (:i, :s, '2026-01-01', '2026-01-01', 'forged', 't', '1', "
                              "'api', :h, :h)"), {"i": str(row_id), "s": seq, "h": "0" * 64})
    with engine.connect() as conn:
        assert conn.execute(text("SELECT action FROM audit_events")).scalars().all() == ["x"]


def test_decode_rejects_token_without_subject_or_expiry():
    import jwt
    from app.core.security import decode_access_token
    from app.core.config import get_settings
    token = jwt.encode({"sub": "abc"}, get_settings().jwt_secret, algorithm="HS256")  # no exp
    assert decode_access_token(token) is None
