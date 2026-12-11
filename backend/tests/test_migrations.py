"""Run the real Alembic chain (tests elsewhere use create_all, which would hide a broken migration)."""
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect

from app.core.database import Base
import app.models  # noqa: F401  (register tables)

ROOT = Path(__file__).resolve().parents[1]


def _alembic(url: str, *args: str) -> str:
    env = {**os.environ, "SWP_DATABASE_URL": url, "SWP_JWT_SECRET": "x" * 40}
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def test_single_head_and_upgrade_head_matches_models(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    assert len(_alembic(url, "heads").strip().splitlines()) == 1, "multiple Alembic heads"
    _alembic(url, "upgrade", "head")
    insp = inspect(create_engine(url))
    have = set(insp.get_table_names()) - {"alembic_version"}
    want = set(Base.metadata.tables)
    assert have == want, f"missing: {want - have}; extra: {have - want}"
    for name, table in Base.metadata.tables.items():
        cols = {c["name"] for c in insp.get_columns(name)}
        assert cols == {c.name for c in table.columns}, f"{name}: {cols ^ {c.name for c in table.columns}}"
