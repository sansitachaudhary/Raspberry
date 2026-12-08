<<<<<<< Updated upstream
from fastapi import APIRouter, Depends, File, Request, UploadFile
from sqlalchemy.orm import Session
=======
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
>>>>>>> Stashed changes

from app.core.config import settings
from app.core.deps import expire_verification_if_due, get_current_student, require_roles
from app.database.connection import get_db
from app.models.student import Student
from app.models.user import User
from app.models.verification_attempt import VerificationAttempt
from app.schemas.student import (
    EmailOtpConfirmRequest,
    EmailOtpRequestResponse,
<<<<<<< Updated upstream
    IdCardVerificationResponse,
=======
    StudentDocumentReviewDecision,
    StudentDocumentReviewItem,
    StudentDocumentReviewResult,
>>>>>>> Stashed changes
    StudentProfile,
    StudentStatusResponse,
    VerificationDocumentSubmissionResponse,
)
from app.services.audit import log_action
from app.services.email_verification import confirm_email_otp, mask_email, request_email_otp
<<<<<<< Updated upstream
from app.services.id_verification import verify_with_id_card
=======
from app.services.id_card_storage import (
    DocumentTooLargeError,
    DocumentValidationError,
    delete_document,
    document_path,
    store_document,
)
from app.services.student_document_verification import apply_document_decision
>>>>>>> Stashed changes

router = APIRouter(prefix="/students", tags=["Students"])

# Keep document review in its own sub-router, mounted through the already
# registered students router. This avoids editing main.py/shared registration.
document_admin_router = APIRouter(
    prefix="/admin/verification/documents",
    tags=["Student Verification Admin"],
)


def _latest_document_attempt(db: Session, student_id: int) -> VerificationAttempt | None:
    return db.scalar(
        select(VerificationAttempt)
        .where(
            VerificationAttempt.student_id == student_id,
            VerificationAttempt.method == "id_card",
        )
        .order_by(VerificationAttempt.created_at.desc(), VerificationAttempt.attempt_id.desc())
        .limit(1)
    )


@router.get("/status", response_model=StudentStatusResponse)
def verification_status(
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    expire_verification_if_due(student, db)
    profile = StudentProfile.from_student(student)
    latest_document = _latest_document_attempt(db, student.student_id)

    return StudentStatusResponse(
        status=student.verification_status,
        rejection_reason=profile.rejection_reason,
        institutional_email_verified=student.institutional_email_verified,
        verification_method=student.verification_method,
        valid_until=student.verification_valid_until,
        attempts_used=student.verification_attempts,
        attempts_remaining=max(0, settings.MAX_VERIFICATION_ATTEMPTS - student.verification_attempts),
        document_review_status=latest_document.status if latest_document else None,
        document_rejection_reason=(
            latest_document.decision_reason
            if latest_document and latest_document.status == "rejected"
            else None
        ),
        document_submitted_at=latest_document.created_at if latest_document else None,
    )


@router.post("/verify/email/request", response_model=EmailOtpRequestResponse)
def request_email_code(
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    user: User = student.user
    code = request_email_otp(db, user, student)

    return EmailOtpRequestResponse(
        message="Verification code sent",
        sent_to=mask_email(user.email),
        expires_in_seconds=settings.OTP_EXPIRE_MINUTES * 60,
        dev_otp=code if settings.EMAIL_DEBUG and settings.APP_ENV in ("development", "test") else None,
    )


@router.post("/verify/email/confirm", response_model=StudentProfile)
def confirm_email_code(
    payload: EmailOtpConfirmRequest,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    confirm_email_otp(db, student.user, student, payload.otp)
    db.refresh(student)
    return StudentProfile.from_student(student)


<<<<<<< Updated upstream
@router.post("/verify/id-card", response_model=IdCardVerificationResponse)
def verify_id_card(
    request: Request,
    file: UploadFile = File(..., description="Photo of your student ID card (JPEG, PNG or WEBP, max 5 MB)"),
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    attempt = verify_with_id_card(db, student, file,
                                  ip_address=request.client.host if request.client else None)
    return IdCardVerificationResponse(
        status=attempt.status,
        message=attempt.decision_reason,
        match_score=attempt.match_score,
        attempts_remaining=max(0, settings.MAX_VERIFICATION_ATTEMPTS - student.verification_attempts),
    )
=======
@router.post(
    "/verification/document",
    response_model=VerificationDocumentSubmissionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def submit_verification_document(
    file: UploadFile = File(...),
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Submit one supplementary ID image for the authenticated student's review."""
    maximum = settings.MAX_UPLOAD_MB * 1024 * 1024
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(min(64 * 1024, maximum + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > maximum:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The uploaded file exceeds the configured size limit")
    contents = b"".join(chunks)

    stored_key: str | None = None
    try:
        locked_student = db.scalar(
            select(Student).where(Student.student_id == student.student_id).with_for_update()
        )
        if locked_student is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Student record not found")

        latest = _latest_document_attempt(db, locked_student.student_id)
        if latest and latest.status == "under_review":
            raise HTTPException(status.HTTP_409_CONFLICT, "A document is already awaiting review")
        if latest and latest.status == "verified":
            raise HTTPException(status.HTTP_409_CONFLICT, "A document has already been approved")
        if locked_student.verification_attempts >= settings.MAX_VERIFICATION_ATTEMPTS:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Document submission attempt limit reached")

        # The original filename and client-supplied MIME type are never trusted or stored.
        stored_key, _media_type = store_document(contents)
        attempt = VerificationAttempt(
            student_id=locked_student.student_id,
            method="id_card",
            status="under_review",
            document_path=stored_key,
            decision_reason=None,
        )
        db.add(attempt)
        locked_student.verification_attempts += 1
        db.flush()
        log_action(
            db,
            action="student_document_submitted",
            entity_type="verification_attempt",
            entity_id=attempt.attempt_id,
            user_id=student.user_id,
        )
        db.commit()
        db.refresh(attempt)
        return VerificationDocumentSubmissionResponse(
            attempt_id=attempt.attempt_id,
            status="under_review",
            submitted_at=attempt.created_at,
            message="Your document was submitted for review.",
        )
    except DocumentTooLargeError as exc:
        db.rollback()
        if stored_key:
            delete_document(stored_key)
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, str(exc)) from exc
    except DocumentValidationError as exc:
        db.rollback()
        if stored_key:
            delete_document(stored_key)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except HTTPException:
        db.rollback()
        if stored_key:
            delete_document(stored_key)
        raise
    except Exception:
        db.rollback()
        if stored_key:
            delete_document(stored_key)
        raise
    finally:
        await file.close()


@document_admin_router.get("", response_model=list[StudentDocumentReviewItem])
def list_pending_document_reviews(
    limit: int = Query(default=50, ge=1, le=100),
    _admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    attempts = db.scalars(
        select(VerificationAttempt)
        .where(
            VerificationAttempt.method == "id_card",
            VerificationAttempt.status == "under_review",
        )
        .options(
            selectinload(VerificationAttempt.student).selectinload(Student.user),
            selectinload(VerificationAttempt.student).selectinload(Student.university),
        )
        .order_by(VerificationAttempt.created_at.asc(), VerificationAttempt.attempt_id.asc())
        .limit(limit)
    ).all()
    return [
        StudentDocumentReviewItem(
            attempt_id=attempt.attempt_id,
            student_id=attempt.student.student_id,
            student_name=attempt.student.user.name,
            student_email=attempt.student.user.email,
            university_name=attempt.student.university.name,
            enrollment_number=attempt.student.enrollment_number,
            status="under_review",
            submitted_at=attempt.created_at,
        )
        for attempt in attempts
    ]


@document_admin_router.get(
    "/{attempt_id}/file",
    response_class=FileResponse,
    responses={
        200: {
            "description": "Private student ID image",
            "content": {
                "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
                "image/png": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
def retrieve_document_for_review(
    attempt_id: int,
    _admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> FileResponse:
    attempt = db.get(VerificationAttempt, attempt_id)
    if attempt is None or attempt.method != "id_card" or not attempt.document_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document submission not found")
    try:
        path = document_path(attempt.document_path)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document submission not found") from exc
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document file is no longer available")
    media_type = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return FileResponse(
        path,
        media_type=media_type,
        filename=f"student-verification-{attempt.attempt_id}{path.suffix.lower()}",
    )


@document_admin_router.post("/{attempt_id}/decision", response_model=StudentDocumentReviewResult)
def decide_document_review(
    attempt_id: int,
    payload: StudentDocumentReviewDecision,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    attempt = db.scalar(
        select(VerificationAttempt)
        .where(VerificationAttempt.attempt_id == attempt_id)
        .options(selectinload(VerificationAttempt.student))
        .with_for_update()
    )
    if attempt is None or attempt.method != "id_card":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document submission not found")
    if attempt.status != "under_review":
        raise HTTPException(status.HTTP_409_CONFLICT, "Document submission has already been reviewed")

    now = datetime.now(timezone.utc)
    student = attempt.student
    approved = payload.decision == "approve"
    apply_document_decision(
        attempt,
        student,
        approved=approved,
        reason=payload.rejection_reason,
        reviewer_id=admin.user_id,
        reviewed_at=now,
    )

    log_action(
        db,
        action="student_document_approved" if approved else "student_document_rejected",
        entity_type="verification_attempt",
        entity_id=attempt.attempt_id,
        user_id=admin.user_id,
        description=None if approved else payload.rejection_reason,
    )
    db.commit()
    db.refresh(attempt)
    db.refresh(student)
    return StudentDocumentReviewResult(
        attempt_id=attempt.attempt_id,
        document_review_status=attempt.status,
        student_verification_status=student.verification_status,
        institutional_email_verified=student.institutional_email_verified,
        reviewed_at=attempt.reviewed_at,
    )


router.include_router(document_admin_router)
>>>>>>> Stashed changes
