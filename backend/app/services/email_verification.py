import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.email_otp import EmailOTP
from app.models.student import Student
from app.models.user import User
from app.models.verification_attempt import VerificationAttempt
from app.services.audit import log_action
from app.services.email_sender import send_otp_email
from app.services.id_verification import verification_expiry

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash_otp(user_id: int, code: str) -> str:
    # HMAC with the server secret: without the key, a leaked hash can't be brute-forced.
    # user_id is mixed in so the same code for two users gives different hashes.
    message = f"{user_id}:{code}".encode()
    return hmac.new(settings.JWT_SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()


def email_matches_domain(email: str, domain: str) -> bool:
    """'a@gbu.ac.in' and 'a@cse.gbu.ac.in' match 'gbu.ac.in'; 'a@fakegbu.ac.in' does NOT."""
    email_domain = email.rsplit("@", 1)[-1].lower()
    domain = domain.lower().lstrip("@")
    return email_domain == domain or email_domain.endswith("." + domain)


def mask_email(email: str) -> str:
    """'anant.sahu@gbu.ac.in' -> 'a********@gbu.ac.in'"""
    local, _, domain = email.partition("@")
    return f"{local[:1]}{'*' * max(len(local) - 1, 1)}@{domain}"


def request_email_otp(db: Session, user: User, student: Student) -> str:
    """Creates and sends a new OTP. Returns the plain code (only so dev mode can show it)."""
    if student.verification_status == "verified":
        raise HTTPException(status.HTTP_409_CONFLICT, "You are already verified")

    domain = student.university.email_domain
    if not domain:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Email verification isn't available for your university. Please upload your student ID card.",
        )
    if not email_matches_domain(user.email, domain):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Your account email is not a @{domain} address. Please upload your student ID card instead.",
        )

    # Cooldown: block resending within N seconds of the last code
    latest = db.scalar(
        select(EmailOTP).where(EmailOTP.user_id == user.user_id).order_by(EmailOTP.created_at.desc())
    )
    if latest and latest.created_at and _now() - latest.created_at < timedelta(seconds=settings.OTP_RESEND_COOLDOWN_SECONDS):
        wait = settings.OTP_RESEND_COOLDOWN_SECONDS - int((_now() - latest.created_at).total_seconds())
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, f"Please wait {wait}s before requesting a new code")

    # Cancel any older unused codes, so only the newest one works
    db.execute(
        update(EmailOTP)
        .where(EmailOTP.user_id == user.user_id, EmailOTP.consumed_at.is_(None))
        .values(consumed_at=_now())
    )

    code = f"{secrets.randbelow(1_000_000):06d}"   # secrets, NOT random: random is predictable
    db.add(EmailOTP(
        user_id=user.user_id,
        email=user.email,
        otp_hash=_hash_otp(user.user_id, code),
        expires_at=_now() + timedelta(minutes=settings.OTP_EXPIRE_MINUTES),
        attempts=0,
    ))
    log_action(db, action="email_otp_requested", entity_type="student",
               entity_id=student.student_id, user_id=user.user_id)
    db.commit()

    send_otp_email(user.email, code)   # after commit: never send a code that wasn't saved
    return code


def confirm_email_otp(db: Session, user: User, student: Student, code: str) -> None:
    if student.verification_status == "verified":
        raise HTTPException(status.HTTP_409_CONFLICT, "You are already verified")

    # FOR UPDATE locks this row until commit: two confirms at once can't both succeed
    otp = db.scalar(
        select(EmailOTP)
        .where(EmailOTP.user_id == user.user_id, EmailOTP.consumed_at.is_(None))
        .order_by(EmailOTP.created_at.desc())
        .with_for_update()
    )

    if otp is None or otp.expires_at < _now():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Your code has expired. Please request a new one.")

    if otp.attempts >= settings.OTP_MAX_ATTEMPTS:
        otp.consumed_at = _now()
        db.commit()
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong attempts. Please request a new code.")

    if not hmac.compare_digest(otp.otp_hash, _hash_otp(user.user_id, code)):
        otp.attempts += 1
        remaining = settings.OTP_MAX_ATTEMPTS - otp.attempts
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Incorrect code. {remaining} attempt(s) left.")

    # ✅ correct code
    now = _now()
    otp.consumed_at = now
    student.institutional_email_verified = True
    student.verification_status = "verified"
    student.verification_method = "institutional_email"
    student.verified_at = now
    student.verification_valid_until = verification_expiry(db, student)
    student.review_notes = None

    db.add(VerificationAttempt(
        student_id=student.student_id,
        method="institutional_email",
        status="verified",
        decision_reason="Institutional email confirmed via OTP",
    ))
    log_action(db, action="student_verified", entity_type="student", entity_id=student.student_id,
               user_id=user.user_id, description="method=institutional_email")
    db.commit()