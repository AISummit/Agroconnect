"""Pytest fixtures: isolated database per test, seeded demo data, API client.

Environment is configured *before* importing app modules so the settings cache
and the SQLAlchemy engine bind to a throwaway SQLite file.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TEST_DIR = tempfile.mkdtemp(prefix="agroconnect-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TEST_DIR) / 'test.db'}"
os.environ["ENVIRONMENT"] = "test"
os.environ["DEMO_MODE"] = "true"
os.environ["DEMO_RESET_ON_START"] = "false"
os.environ["JWT_SECRET"] = "test-secret-do-not-use-in-production"
os.environ["RATE_LIMIT_PER_MINUTE"] = "100000"
os.environ["RATE_LIMIT_AUTH_PER_MINUTE"] = "100000"
os.environ["UPLOAD_DIR"] = str(Path(_TEST_DIR) / "uploads")
os.environ["LLM_PROVIDER"] = "heuristic"
os.environ["PAYMENT_PROVIDER"] = "demo"
os.environ["WHATSAPP_DRY_RUN"] = "true"
os.environ["LOG_LEVEL"] = "WARNING"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.db import SessionLocal, drop_all, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.seed import DEMO_ACCOUNTS, DEMO_PASSWORD, ensure_seed_data  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def fresh_db(client):
    """Recreate and reseed the database for every test (deterministic isolation)."""
    drop_all()
    init_db()
    ensure_seed_data()
    yield


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _login(client: TestClient, email: str, password: str = DEMO_PASSWORD) -> str:
    response = client.post("/api/v1/auth/login", json={"identifier": email, "password": password})
    assert response.status_code == 200, response.text
    payload = response.json()
    return payload["access_token"]


@pytest.fixture()
def token_factory(client):
    cache: dict[str, str] = {}

    def _token(account: str) -> str:
        email = DEMO_ACCOUNTS.get(account, account)
        if email not in cache:
            cache[email] = _login(client, email)
        return cache[email]

    return _token


@pytest.fixture()
def auth(token_factory):
    def _auth(account: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token_factory(account)}"}

    return _auth


@pytest.fixture()
def accounts(db):
    return {
        key: db.execute(select(User).where(User.email == email)).scalar_one()
        for key, email in DEMO_ACCOUNTS.items()
    }
