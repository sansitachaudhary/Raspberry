"""Auth (register, login, /me, role guards) and institutional email OTP verification."""
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_access_token
from app.database.connection import engine, get_db
from app.main import app
from app.models.email_otp import EmailOTP
from app.models.hostel import Hostel
from app.models.student import Student
from app.models.student_registry import StudentRegistryRecord
from app.models.university import University
from app.models.user import User
from app.services import email_verification

PASSWORD = "password123"


# ---------- fixtures and helpers ----------

@pytest.fixture
def db():
    """Each test runs in a transaction that is rolled back: the real database never changes."""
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
    uni = University(name=f"Auth Test University {tag}", email_domain=f"{tag}.test.ac.in")
    db.add(uni)
    db.flush()
    db.add(Hostel(university_id=uni.university_id, name="Hostel A"))
    db.flush()
    return uni


@pytest.fixture(autouse=True)
def dev_email_mode(monkeypatch):
    """Return the OTP in the response (EMAIL_DEBUG) so tests can read it."""
    monkeypatch.setattr(settings, "APP_ENV", "test")
    monkeypatch.setattr(settings, "EMAIL_DEBUG", True)


def register(client, university, email=None, roll=None, **extra):
    body = {
        "name": "Test Student",
        "email": email or f"student-{uuid4().hex[:8]}@{university.email_domain}",
        "password": PASSWORD,
        "university_id": university.university_id,
        "hostel_id": None,
        "student_roll_no": roll or f"ROLL-{uuid4().hex[:8]}",
        **extra,
    }
    return client.post("/api/v1/auth/register", json=body)


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def registered_token(client, university, **kwargs) -> str:
    r = register(client, university, **kwargs)
    assert r.status_code == 201, r.json()
    return r.json()["access_token"]


# ---------- register ----------

def test_register_creates_pending_student(client, university):
    r = register(client, university)

    assert r.status_code == 201
    body = r.json()
    assert body["access_token"]
    assert body["user"]["role"] == "student"
    assert body["verification_status"] == "pending"
    assert body["student"]["verification_status"] == "pending"


def test_register_ignores_a_requested_role(client, university):
    r = register(client, university, role="admin")

    assert r.status_code == 201
    assert r.json()["user"]["role"] == "student"


def test_password_is_stored_hashed(db, client, university):
    email = f"hash-{uuid4().hex[:8]}@{university.email_domain}"
    register(client, university, email=email)

    user = db.scalar(select(User).where(User.email == email))
    assert user.password_hash != PASSWORD


def test_duplicate_email_is_rejected_case_insensitively(client, university):
    email = f"dup-{uuid4().hex[:8]}@{university.email_domain}"
    register(client, university, email=email)

    r = register(client, university, email=email.upper())

    assert r.status_code == 409


def test_duplicate_enrollment_number_is_rejected_after_normalising(client, university):
    register(client, university, roll="GBU/21/CS-045")

    r = register(client, university, roll="  gbu/21/cs-045 ")

    assert r.status_code == 409


def test_register_rejects_unknown_university(client, university):
    r = client.post("/api/v1/auth/register", json={
        "name": "Test Student", "email": f"x-{uuid4().hex[:8]}@example.com", "password": PASSWORD,
        "university_id": 999_999_999, "hostel_id": None, "student_roll_no": "R1",
    })
    assert r.status_code == 400


def test_register_rejects_hostel_from_another_university(db, client, university):
    other = University(name=f"Other University {uuid4().hex[:8]}")
    db.add(other)
    db.flush()
    foreign_hostel = Hostel(university_id=other.university_id, name="Elsewhere")
    db.add(foreign_hostel)
    db.flush()

    r = register(client, university, hostel_id=foreign_hostel.hostel_id)

    assert r.status_code == 400


# ---------- login ----------

def test_login_with_correct_password(client, university):
    email = f"login-{uuid4().hex[:8]}@{university.email_domain}"
    register(client, university, email=email)

    r = client.post("/api/v1/auth/login", json={"email": email.upper(), "password": PASSWORD})

    assert r.status_code == 200
    assert r.json()["access_token"]


def test_wrong_password_and_unknown_email_get_the_same_answer(client, university):
    email = f"login-{uuid4().hex[:8]}@{university.email_domain}"
    register(client, university, email=email)

    wrong_password = client.post("/api/v1/auth/login", json={"email": email, "password": "not-the-password"})
    unknown_email = client.post("/api/v1/auth/login", json={"email": f"nobody-{email}", "password": PASSWORD})

    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()   # doesn't reveal which emails exist


def test_deactivated_account_cannot_log_in(db, client, university):
    email = f"inactive-{uuid4().hex[:8]}@{university.email_domain}"
    register(client, university, email=email)
    db.scalar(select(User).where(User.email == email)).is_active = False
    db.flush()

    r = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})

    assert r.status_code == 403


# ---------- tokens and /auth/me ----------

def test_me_returns_the_logged_in_student(client, university):
    token = registered_token(client, university, roll="ME-001")

    r = client.get("/api/v1/auth/me", headers=bearer(token))

    assert r.status_code == 200
    assert r.json()["student"]["enrollment_number"] == "ME-001"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer not-a-real-token"}])
def test_me_needs_a_valid_token(client, headers):
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_token_stops_working_when_account_is_deactivated(db, client, university):
    email = f"deact-{uuid4().hex[:8]}@{university.email_domain}"
    token = registered_token(client, university, email=email)
    db.scalar(select(User).where(User.email == email)).is_active = False
    db.flush()

    assert client.get("/api/v1/auth/me", headers=bearer(token)).status_code == 401


def test_role_comes_from_the_database_not_the_token(db, client, university):
    """A token that claims 'admin' gives nothing if the user is really a student."""
    email = f"claim-{uuid4().hex[:8]}@{university.email_domain}"
    register(client, university, email=email)
    user = db.scalar(select(User).where(User.email == email))
    forged, _ = create_access_token(user.user_id, "admin")

    r = client.get("/api/v1/admin/verifications/pending", headers=bearer(forged))

    assert r.status_code == 403


def test_unverified_student_cannot_place_an_order(client, university):
    token = registered_token(client, university)

    r = client.post("/api/v1/orders", json={}, headers=bearer(token))

    assert r.status_code == 403


def test_verification_expires_after_valid_until(db, client, university):
    email = f"expiry-{uuid4().hex[:8]}@{university.email_domain}"
    token = registered_token(client, university, email=email)
    student = db.scalar(select(Student).join(User).where(User.email == email))
    student.verification_status = "verified"
    student.verification_valid_until = datetime.now(timezone.utc) - timedelta(days=1)
    db.flush()

    r = client.get("/api/v1/students/status", headers=bearer(token))

    assert r.json()["status"] == "expired"


# ---------- email OTP ----------

def request_otp(client, token):
    return client.post("/api/v1/students/verify/email/request", headers=bearer(token))


def confirm_otp(client, token, otp):
    return client.post("/api/v1/students/verify/email/confirm", json={"otp": otp}, headers=bearer(token))


def wrong_code(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def test_email_otp_verifies_student(client, university):
    token = registered_token(client, university)

    r = request_otp(client, token)
    assert r.status_code == 200
    assert "*" in r.json()["sent_to"]          # email is masked
    r = confirm_otp(client, token, r.json()["dev_otp"])

    assert r.status_code == 200
    assert r.json()["verification_status"] == "verified"
    status = client.get("/api/v1/students/status", headers=bearer(token)).json()
    assert status["verification_method"] == "institutional_email"
    assert status["institutional_email_verified"] is True


def test_email_verification_never_outlasts_the_course(db, client, university):
    """Same rule as ID cards: verified for a year, but never past the course end in the registry."""
    course_end = date.today() + timedelta(days=30)
    db.add(StudentRegistryRecord(university_id=university.university_id, enrollment_number="COURSE-END-1",
                                 full_name="Test Student", valid_until=course_end))
    db.flush()
    token = registered_token(client, university, roll="COURSE-END-1")

    confirm_otp(client, token, request_otp(client, token).json()["dev_otp"])

    valid_until = client.get("/api/v1/students/status", headers=bearer(token)).json()["valid_until"]
    assert datetime.fromisoformat(valid_until) < datetime.combine(
        course_end + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc
    )


def test_otp_is_stored_hashed(db, client, university):
    email = f"otp-{uuid4().hex[:8]}@{university.email_domain}"
    token = registered_token(client, university, email=email)

    code = request_otp(client, token).json()["dev_otp"]

    otp = db.scalar(select(EmailOTP).where(EmailOTP.email == email))
    assert otp.otp_hash != code
    assert code not in otp.otp_hash


def test_otp_is_hidden_when_email_debug_is_off(client, university, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_DEBUG", False)
    # pretend a real mail server accepted the email
    monkeypatch.setattr(email_verification, "send_otp_email", lambda to, code: None)
    token = registered_token(client, university)

    r = request_otp(client, token)

    assert r.status_code == 200
    assert r.json()["dev_otp"] is None


def test_otp_request_fails_honestly_when_email_cannot_be_sent(client, university, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_DEBUG", False)   # and no SMTP server configured
    token = registered_token(client, university)

    r = request_otp(client, token)

    assert r.status_code == 503
    assert "dev_otp" not in r.text or r.json().get("dev_otp") is None


def test_email_from_another_domain_cannot_use_otp(client, university):
    token = registered_token(client, university, email=f"x-{uuid4().hex[:8]}@gmail.com")

    assert request_otp(client, token).status_code == 400


def test_lookalike_domain_cannot_use_otp(client, university):
    token = registered_token(client, university, email=f"x-{uuid4().hex[:8]}@fake{university.email_domain}")

    assert request_otp(client, token).status_code == 400


def test_university_without_email_domain_cannot_use_otp(db, client, university):
    university.email_domain = None
    db.flush()
    token = registered_token(client, university, email=f"x-{uuid4().hex[:8]}@example.com")

    assert request_otp(client, token).status_code == 400


def test_new_code_cannot_be_requested_during_cooldown(client, university):
    token = registered_token(client, university)
    request_otp(client, token)

    assert request_otp(client, token).status_code == 429


def test_wrong_code_counts_down_then_locks(client, university, monkeypatch):
    monkeypatch.setattr(settings, "OTP_MAX_ATTEMPTS", 2)
    token = registered_token(client, university)
    code = request_otp(client, token).json()["dev_otp"]

    first = confirm_otp(client, token, wrong_code(code))
    second = confirm_otp(client, token, wrong_code(code))   # last allowed guess -> account locked
    locked = confirm_otp(client, token, code)               # even the right code is refused now

    assert first.status_code == 400 and "1 attempt(s) left" in first.json()["detail"]
    assert second.status_code == 429
    assert locked.status_code == 429


def test_expired_code_is_refused(db, client, university):
    email = f"exp-{uuid4().hex[:8]}@{university.email_domain}"
    token = registered_token(client, university, email=email)
    code = request_otp(client, token).json()["dev_otp"]
    db.scalar(select(EmailOTP).where(EmailOTP.email == email)).expires_at = (
        datetime.now(timezone.utc) - timedelta(minutes=1)
    )
    db.flush()

    assert confirm_otp(client, token, code).status_code == 400


def test_requesting_a_new_code_cancels_the_old_one(client, university, monkeypatch):
    monkeypatch.setattr(settings, "OTP_RESEND_COOLDOWN_SECONDS", 0)
    token = registered_token(client, university)
    old_code = request_otp(client, token).json()["dev_otp"]
    new_code = request_otp(client, token).json()["dev_otp"]

    if old_code != new_code:   # 1-in-a-million chance they are equal
        assert confirm_otp(client, token, old_code).status_code == 400
    assert confirm_otp(client, token, new_code).status_code == 200


def test_verified_student_cannot_request_another_code(client, university):
    token = registered_token(client, university)
    confirm_otp(client, token, request_otp(client, token).json()["dev_otp"])

    assert request_otp(client, token).status_code == 409
