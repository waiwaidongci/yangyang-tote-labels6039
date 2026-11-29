import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

os.environ["REPOSITORY_BACKEND"] = "memory"
os.environ["JWT_SECRET"] = "test-secret-0123456789abcdef0123456789abcdef"
os.environ["SEED_DEMO"] = "false"

DEMO_PASSWORD = "Local-demo-2026!"


@pytest.fixture()
def repo():
    from src.models import reset_memory, shared_memory
    reset_memory()
    return shared_memory()


@pytest.fixture()
def users(repo):
    from uuid import uuid4
    from src.security import password_digest
    accounts = {}
    for name, role in (("analyst", "analyst"), ("reviewer", "reviewer"), ("reader", "reader")):
        user_id = str(uuid4())
        repo.insert_user(user_id, name, role, password_digest(DEMO_PASSWORD))
        accounts[name] = repo.user_by_username(name)
    return accounts


@pytest.fixture()
def client(users):
    from fastapi.testclient import TestClient
    from src.app import app
    with TestClient(app) as test_client:
        yield test_client


def login(client, username: str) -> dict:
    response = client.post("/api/auth/login",
                           json={"username": username, "password": DEMO_PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}
