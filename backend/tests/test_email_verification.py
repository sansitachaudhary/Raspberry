from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.database.base import Base
from app.models.email_otp import EmailOTP
from app.models.student import Student
from app.models.university import University
from app.models.user import User
from app.models.verification_attempt import VerificationAttempt
from app.services import email_verification
from app.services.email_sender import EmailDeliveryError


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def student_account(db):
    university = University(name="Test University", email_domain="gbu.ac.in")
    user = User(name="Test Student", email="student@gbu.ac.in", password_hash="hash", role="student")
    db.add_all([university, user])
    db.flush()
    student = Student(
        user_id=user.user_id,
        university_id=university.university_id,
        enrollment_number="TEST-001",
        verification_status="pending",
    )
    db.add(student)
    db.commit()
    return user, student


def capture_email(monkeypatch):
    sent = []
    monkeypatch.setattr(email_verification, "send_otp_email", lambda address, code: sent.append((address, code)))
    return sent


def test_domain_matching_rejects_lookalikes():
    assert email_verification.email_matches_domain("student@gbu.ac.in", "gbu.ac.in")
    assert email_verification.email_matches_domain("student@cse.gbu.ac.in", "gbu.ac.in")
    assert not email_verification.email_matches_domain("student@fakegbu.ac.in", "gbu.ac.in")


def test_successful_otp_verifies_student_and_creates_attempt(db, student_account, monkeypatch):
    user, student = student_account
    sent = capture_email(monkeypatch)

    code = email_verification.request_email_otp(db, user, student)
    otp = db.scalar(select(EmailOTP).where(EmailOTP.user_id == user.user_id))
    assert sent == [(user.email, code)]
    assert len(code) == 6 and code.isdigit()
    assert code not in otp.otp_hash

    email_verification.confirm_email_otp(db, user, student, code)
    db.refresh(student)
    assert student.institutional_email_verified is True
    assert student.verification_status == "verified"
    assert student.verification_method == "institutional_email"
    attempt = db.scalar(select(VerificationAttempt).where(VerificationAttempt.method == "institutional_email"))
    assert attempt is not None and attempt.status == "verified"
    assert otp.consumed_at is not None


def test_wrong_code_counts_per_otp_and_locks_on_limit(db, student_account, monkeypatch):
    user, student = student_account
    monkeypatch.setattr(settings, "OTP_MAX_ATTEMPTS", 2)
    capture_email(monkeypatch)
    email_verification.request_email_otp(db, user, student)

    with pytest.raises(HTTPException) as first:
        email_verification.confirm_email_otp(db, user, student, "000000")
    assert first.value.status_code == 400
    otp = db.scalar(select(EmailOTP).where(EmailOTP.user_id == user.user_id))
    assert otp.attempts == 1
    assert student.verification_attempts == 0

    with pytest.raises(HTTPException) as second:
        email_verification.confirm_email_otp(db, user, student, "000000")
    assert second.value.status_code == 429
    assert otp.attempts == 2 and otp.consumed_at is not None


def test_expired_otp_is_consumed_and_cannot_be_reused(db, student_account, monkeypatch):
    user, student = student_account
    capture_email(monkeypatch)
    code = email_verification.request_email_otp(db, user, student)
    otp = db.scalar(select(EmailOTP).where(EmailOTP.user_id == user.user_id))
    otp.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()

    with pytest.raises(HTTPException) as expired:
        email_verification.confirm_email_otp(db, user, student, code)
    assert expired.value.status_code == 400
    assert otp.consumed_at is not None
    with pytest.raises(HTTPException):
        email_verification.confirm_email_otp(db, user, student, code)


def test_resend_invalidates_previous_code_and_obeys_cooldown(db, student_account, monkeypatch):
    user, student = student_account
    sent = capture_email(monkeypatch)
    first_code = email_verification.request_email_otp(db, user, student)

    with pytest.raises(HTTPException) as cooldown:
        email_verification.request_email_otp(db, user, student)
    assert cooldown.value.status_code == 429

    monkeypatch.setattr(settings, "OTP_RESEND_COOLDOWN_SECONDS", 0)
    second_code = email_verification.request_email_otp(db, user, student)
    assert first_code != second_code
    rows = db.scalars(select(EmailOTP).where(EmailOTP.user_id == user.user_id).order_by(EmailOTP.otp_id)).all()
    assert rows[0].consumed_at is not None
    assert rows[1].consumed_at is None
    assert len(sent) == 2


def test_delivery_failure_invalidates_code_and_returns_service_unavailable(db, student_account, monkeypatch):
    user, student = student_account

    def fail_delivery(_address, _code):
        raise EmailDeliveryError("provider unavailable")

    monkeypatch.setattr(email_verification, "send_otp_email", fail_delivery)
    with pytest.raises(HTTPException) as failure:
        email_verification.request_email_otp(db, user, student)
    assert failure.value.status_code == 503
    otp = db.scalar(select(EmailOTP).where(EmailOTP.user_id == user.user_id))
    assert otp.consumed_at is not None


def test_document_rejection_does_not_revoke_email_verified_access(db, student_account):
    from app.services.student_document_verification import apply_document_decision

    _user, student = student_account
    student.institutional_email_verified = True
    student.verification_status = "verified"
    student.verification_method = "institutional_email"
    student.verified_at = datetime.now(timezone.utc)
    student.review_notes = None
    attempt = VerificationAttempt(
        student_id=student.student_id,
        method="id_card",
        status="under_review",
        document_path="opaque.png",
    )
    db.add(attempt)
    db.flush()

    apply_document_decision(
        attempt,
        student,
        approved=False,
        reason="Image is unclear",
        reviewer_id=999,
        reviewed_at=datetime.now(timezone.utc),
    )

    assert attempt.status == "rejected"
    assert attempt.decision_reason == "Image is unclear"
    assert student.institutional_email_verified is True
    assert student.verification_status == "verified"
    assert student.verification_method == "institutional_email"
    assert student.review_notes is None


def test_document_approval_never_grants_email_verification(db, student_account):
    from app.services.student_document_verification import apply_document_decision

    _user, student = student_account
    attempt = VerificationAttempt(student_id=student.student_id, method="id_card", status="under_review")
    db.add(attempt)
    db.flush()
    apply_document_decision(attempt, student, approved=True, reason=None, reviewer_id=999, reviewed_at=datetime.now(timezone.utc))
    assert attempt.status == "verified"
    assert student.institutional_email_verified is False
    assert student.verification_status == "pending"


def test_document_rejection_never_changes_student_access_state(db, student_account):
    from app.services.student_document_verification import apply_document_decision

    _user, student = student_account
    original_status = student.verification_status
    attempt = VerificationAttempt(student_id=student.student_id, method="id_card", status="under_review")
    db.add(attempt)
    db.flush()
    apply_document_decision(attempt, student, approved=False, reason="Unreadable", reviewer_id=999, reviewed_at=datetime.now(timezone.utc))
    assert student.institutional_email_verified is False
    assert student.verification_status == original_status


def test_otp_failure_count_carries_across_resends_and_locks_account(db, student_account, monkeypatch):
    user, student = student_account
    monkeypatch.setattr(settings, "OTP_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(settings, "OTP_LOCKOUT_MINUTES", 10)
    monkeypatch.setattr(settings, "OTP_RESEND_COOLDOWN_SECONDS", 0)
    capture_email(monkeypatch)
    email_verification.request_email_otp(db, user, student)
    with pytest.raises(HTTPException) as first:
        email_verification.confirm_email_otp(db, user, student, "000000")
    assert first.value.status_code == 400
    email_verification.request_email_otp(db, user, student)
    with pytest.raises(HTTPException) as second:
        email_verification.confirm_email_otp(db, user, student, "000000")
    assert second.value.status_code == 429
    db.refresh(student)
    assert student.email_otp_failed_attempts == 2
    assert student.email_otp_locked_until is not None
    with pytest.raises(HTTPException) as blocked:
        email_verification.request_email_otp(db, user, student)
    assert blocked.value.status_code == 429


def test_successful_otp_resets_cumulative_counter(db, student_account, monkeypatch):
    user, student = student_account
    student.email_otp_failed_attempts = 2
    student.email_otp_locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    monkeypatch.setattr(settings, "OTP_RESEND_COOLDOWN_SECONDS", 0)
    capture_email(monkeypatch)
    code = email_verification.request_email_otp(db, user, student)
    email_verification.confirm_email_otp(db, user, student, code)
    db.refresh(student)
    assert student.email_otp_failed_attempts == 0
    assert student.email_otp_locked_until is None


