from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.deps import require_roles
from app.database.connection import get_db
from app.models.student import Student
from app.models.user import User
from app.models.verification_attempt import VerificationAttempt
from app.services.audit import log_action
from app.services.id_storage import delete_id_image
from app.services.id_verification import verification_expiry
from app.services.notification_service import notify

router = APIRouter(prefix="/admin", tags=["Admin"])
require_admin = require_roles("admin")


class VerificationRejectRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _lock_pending_attempt(db: Session, attempt_id: int) -> tuple[VerificationAttempt, Student]:
    """Lock the attempt and its student so two admins can't decide the same card at once."""
    attempt = db.scalar(
        select(VerificationAttempt)
        .where(VerificationAttempt.attempt_id == attempt_id)
        .with_for_update()
    )
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verification attempt not found")
    if attempt.method != "id_card" or attempt.status != "under_review":
        raise HTTPException(status.HTTP_409_CONFLICT, "This verification attempt is not awaiting review")

    student = db.scalar(
    select(Student).where(Student.student_id == attempt.student_id).with_for_update()
)

    if student is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Student not found"
        )

    if student.verification_status != "under_review":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Student verification status has changed. Review is no longer valid.",
        )
    return attempt, student


@router.get("/verifications/pending")
def get_pending_verifications(
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    attempts = db.scalars(
        select(VerificationAttempt)
        .where(
            VerificationAttempt.status == "under_review",
            VerificationAttempt.method == "id_card",
        )
        # load students, users and universities in 3 queries total, not 3 per attempt
        .options(
            selectinload(VerificationAttempt.student).selectinload(Student.user),
            selectinload(VerificationAttempt.student).selectinload(Student.university),
        )
        .order_by(VerificationAttempt.created_at.asc())
    ).all()

    return [
        {
            "attempt_id": attempt.attempt_id,
            "student_id": attempt.student_id,
            "student_name": attempt.student.user.name,
            "student_email": attempt.student.user.email,
            "university": attempt.student.university.name,
            "enrollment_number": attempt.student.enrollment_number,
            "extracted_data": attempt.extracted_data,
            "match_score": attempt.match_score,
            "decision_reason": attempt.decision_reason,
            "submitted_at": attempt.created_at,
        }
        for attempt in attempts
    ]


@router.post("/verifications/{attempt_id}/approve")
def approve_verification(
    attempt_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    attempt, student = _lock_pending_attempt(db, attempt_id)
    now = datetime.now(timezone.utc)
    document_path = attempt.document_path

    attempt.status = "verified"
    attempt.reviewed_by = admin.user_id
    attempt.reviewed_at = now
    attempt.decision_reason = "Student ID card approved by admin"
    attempt.document_path = None          # the photo is deleted below

    student.verification_status = "verified"
    student.verification_method = "id_card"
    student.verified_at = now
    student.verification_valid_until = verification_expiry(db, student)
    student.review_notes = None

    log_action(db, action="student_verified", entity_type="student", entity_id=student.student_id,
               user_id=admin.user_id, description=f"method=id_card; attempt={attempt.attempt_id}",
               ip_address=_client_ip(request))
    notify(db, student.user_id, "id_card_verification_approved", "ID-card verification approved",
           "Your student ID-card verification has been approved.",
           "verification_attempt", attempt.attempt_id)
    db.commit()

    # Delete the ID photo only after the decision is safely saved.
    delete_id_image(document_path)

    return {
        "message": "Student verification approved successfully",
        "attempt_id": attempt.attempt_id,
        "student_id": student.student_id,
        "status": student.verification_status,
    }


@router.post("/verifications/{attempt_id}/reject")
def reject_verification(
    attempt_id: int,
    payload: VerificationRejectRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    attempt, student = _lock_pending_attempt(db, attempt_id)
    reason = payload.reason.strip()
    document_path = attempt.document_path

    attempt.status = "rejected"
    attempt.reviewed_by = admin.user_id
    attempt.reviewed_at = datetime.now(timezone.utc)
    attempt.decision_reason = reason
    attempt.document_path = None

    student.verification_status = "rejected"
    student.review_notes = reason          # shown to the student as rejection_reason

    log_action(db, action="student_verification_rejected", entity_type="student",
               entity_id=student.student_id, user_id=admin.user_id,
               description=f"method=id_card; attempt={attempt.attempt_id}; reason={reason}",
               ip_address=_client_ip(request))
    notify(db, student.user_id, "id_card_verification_rejected", "ID-card verification update",
           f"Your student ID-card verification was not approved. Reason: {reason[:500]}",
           "verification_attempt", attempt.attempt_id)
    db.commit()

    delete_id_image(document_path)

    return {
        "message": "Student verification rejected",
        "attempt_id": attempt.attempt_id,
        "student_id": student.student_id,
        "status": student.verification_status,
        "reason": reason,
    }


@router.get("/verifications/{attempt_id}/document")
def view_verification_document(
    attempt_id: int,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    attempt = db.get(VerificationAttempt, attempt_id)
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verification attempt not found")
    if attempt.method != "id_card" or not attempt.document_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ID card document not found")

    upload_dir = Path(settings.UPLOAD_DIR).resolve()
    document_path = Path(attempt.document_path).resolve()

    # Only ever serve files from inside the private upload folder.
    if not document_path.is_relative_to(upload_dir):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid document path")
    if not document_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Uploaded document is no longer available")

    return FileResponse(
        path=document_path,
        media_type="image/png",            # id_storage saves every card as PNG
        filename=f"id_card_{attempt.attempt_id}.png",
        content_disposition_type="inline",        # show in the browser instead of downloading
        headers={"Cache-Control": "no-store"},   # browsers must not keep a copy of an ID card
    )
