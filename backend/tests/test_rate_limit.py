from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core import rate_limit
from app.core.config import settings
from app.core.rate_limit import RateLimiter
from app.database.connection import engine, get_db
from app.main import app
from app.models.university import University

PASSWORD = "password123"


# ---------- fixtures and helpers ----------

@pytest.fixture
def db():
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def university(db):
    tag = uuid4().hex[:8]
    uni = University(name=f"Rate Limit University {tag}", email_domain=f"{tag}.test.ac.in")
    db.add(uni)
    db.flush()
    return uni


def register(client, university):
    email = f"student-{uuid4().hex[:8]}@{university.email_domain}"
    res = client.post("/api/v1/auth/register", json={
        "name": "Test Student", "email": email, "password": PASSWORD,
        "university_id": university.university_id, "hostel_id": None,
        "student_roll_no": f"RL{uuid4().hex[:8]}",
    })
    assert res.status_code == 201, res.text
    return email


def login(client, email, password=PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


# ---------- the limiter itself ----------

def test_limiter_blocks_after_limit_and_frees_up_after_window(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: now[0])
    limiter = RateLimiter()

    for _ in range(3):
        limiter.hit("k", limit=3, window=60)
    with pytest.raises(HTTPException) as exc:
        limiter.hit("k", limit=3, window=60)
    assert exc.value.status_code == 429
    assert exc.value.headers["Retry-After"] == "60"

    now[0] += 61                       # the old hits have left the window
    limiter.hit("k", limit=3, window=60)


def test_limiter_keys_are_independent():
    limiter = RateLimiter()
    limiter.hit("a", limit=1, window=60)
    limiter.hit("b", limit=1, window=60)   # a different key is not affected


def test_disabled_limiter_never_blocks(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    limiter = RateLimiter()
    for _ in range(10):
        limiter.hit("k", limit=1, window=60)


# ---------- login and register ----------

def test_wrong_passwords_lock_the_account_even_for_the_right_password(client, university, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_FAILURES_PER_EMAIL", 3)
    email = register(client, university)

    for _ in range(3):
        assert login(client, email, "wrong-password").status_code == 401

    res = login(client, email)          # correct password, but locked
    assert res.status_code == 429
    assert res.json()["detail"].startswith("Too many attempts")
    assert "Retry-After" in res.headers


def test_lock_is_per_account(client, university, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_FAILURES_PER_EMAIL", 2)
    victim = register(client, university)
    other = register(client, university)

    for _ in range(2):
        login(client, victim, "wrong-password")

    assert login(client, victim).status_code == 429
    assert login(client, other).status_code == 200


def test_successful_login_clears_earlier_failures(client, university, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_FAILURES_PER_EMAIL", 3)
    email = register(client, university)

    login(client, email, "wrong-password")
    login(client, email, "wrong-password")
    assert login(client, email).status_code == 200      # counter wiped

    login(client, email, "wrong-password")
    login(client, email, "wrong-password")
    assert login(client, email).status_code == 200      # only 2 failures since then


def test_unknown_emails_are_limited_too(client, monkeypatch):
    """Otherwise a 429 would only appear for real accounts and reveal which emails exist."""
    monkeypatch.setattr(settings, "LOGIN_FAILURES_PER_EMAIL", 2)
    email = f"nobody-{uuid4().hex[:8]}@example.com"
    for _ in range(2):
        assert login(client, email, "wrong-password").status_code == 401
    assert login(client, email, "wrong-password").status_code == 429


def test_login_limit_per_ip(client, university, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_LIMIT_PER_IP", 3)
    email = register(client, university)
    for _ in range(3):
        assert login(client, email).status_code == 200
    assert login(client, email).status_code == 429


def test_register_limit_per_ip(client, university, monkeypatch):
    monkeypatch.setattr(settings, "REGISTER_LIMIT_PER_IP", 2)
    register(client, university)
    register(client, university)
    res = client.post("/api/v1/auth/register", json={
        "name": "Third Student", "email": f"third-{uuid4().hex[:8]}@{university.email_domain}",
        "password": PASSWORD, "university_id": university.university_id,
        "hostel_id": None, "student_roll_no": f"RL{uuid4().hex[:8]}",
    })
    assert res.status_code == 429
