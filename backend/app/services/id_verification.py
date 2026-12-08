from datetime import datetime, time, timedelta, timezone

from fastapi import HTTPException, UploadFile, status
from sqlalchemy.orm import Session
from sqlalchemy import select
from app.models.student_registry import StudentRegistryRecord

from app.core.config import settings
from app.models.student import Student
from app.models.verification_attempt import VerificationAttempt
from app.services.audit import log_action
from app.services.id_matching import match_id_card
from app.services.id_storage import delete_id_image, read_and_validate_id_image, save_id_image
from app.services.ocr import extract_text
from app.services.notification_service import notify


# What the student is told about the automatic result: (notification type, title, message).
# The types match the ones admin decisions use, so the app has fewer cases to handle.
_RESULT_NOTICES = {
    "verified": ("id_card_verification_approved", "ID-card verification approved",
                 "Your student ID card matched university records. You can now shop at campus pantries."),
    "under_review": ("id_card_verification_under_review", "ID card sent for review",
                     "We couldn't confirm your ID card automatically, so a pantry admin will check it. "
                     "We'll let you know once it's decided."),
    "rejected": ("id_card_verification_rejected", "ID-card verification update",
                 "Your ID card could not be verified: {reason}"),
}


def verification_expiry(db: Session, student: Student) -> datetime:
    """Verified for VERIFICATION_VALID_DAYS, but never beyond the course end date in the registry."""
    valid_until = datetime.now(timezone.utc) + timedelta(days=settings.VERIFICATION_VALID_DAYS)
    record = db.scalar(select(StudentRegistryRecord).where(
        StudentRegistryRecord.university_id == student.university_id,
        StudentRegistryRecord.enrollment_number == student.enrollment_number,
    ))
    if record is not None:
        course_end = datetime.combine(record.valid_until, time.max, tzinfo=timezone.utc)
        valid_until = min(valid_until, course_end)
    return valid_until


def verify_with_id_card(db: Session, student: Student, file: UploadFile,
                        ip_address: str | None = None) -> VerificationAttempt:
    # 1. Validate the file BEFORE counting an attempt: a broken upload shouldn't cost one.
    image = read_and_validate_id_image(file)

    # 2. Lock this student's row: two uploads at the same moment can't both pass the attempt check.
    db.refresh(student, with_for_update=True)

    if student.verification_status == "verified":
        raise HTTPException(status.HTTP_409_CONFLICT, "You are already verified")
    if student.verification_status == "under_review":
        raise HTTPException(status.HTTP_409_CONFLICT, "Your ID card is already waiting for manual review")
    if student.verification_attempts >= settings.MAX_VERIFICATION_ATTEMPTS:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            "No verification attempts left. Please contact the pantry admin.")

    student.verification_attempts += 1
    is_last_attempt = student.verification_attempts >= settings.MAX_VERIFICATION_ATTEMPTS

    result = match_id_card(db, student, extract_text(image))

    # Never lock a real student out automatically: the last failed attempt goes to a human.
    if result.decision == "rejected" and is_last_attempt and result.appealable:
        result.decision = "under_review"
        result.reason = "Automatic check failed on your last attempt; sent for manual review"

    # Keep the photo ONLY if an admin has to look at it.
    path = save_id_image(image, student.student_id) if result.decision == "under_review" else None

    db.add(attempt := VerificationAttempt(
        student_id=student.student_id,
        method="id_card",
        status=result.decision,
        extracted_data=result.extracted or None,
        match_score=result.score,
        decision_reason=result.reason,
        document_path=path,
    ))

    student.verification_status = result.decision
    student.review_notes = result.reason      # shown to the student only when rejected
    if result.decision == "verified":
        student.verification_method = "id_card"
        student.verified_at = datetime.now(timezone.utc)
        student.verification_valid_until = verification_expiry(db, student)
        student.review_notes = None

    log_action(db, action=f"id_verification_{result.decision}", entity_type="student",
               entity_id=student.student_id, user_id=student.user_id,
               description=result.reason, ip_address=ip_address)
    try:
        db.flush()   # gives the attempt its id, which the notification links to
        kind, title, message = _RESULT_NOTICES[result.decision]
        notify(db, student.user_id, kind, title, message.format(reason=result.reason),
               "verification_attempt", attempt.attempt_id)
        db.commit()
    except Exception:
        db.rollback()
        delete_id_image(path)   # don't leave an orphan file if the DB write failed
        raise

    db.refresh(attempt)
    return attempt