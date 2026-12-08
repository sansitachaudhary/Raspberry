"""Business rules for supplementary student ID document review."""
from datetime import datetime

from app.models.student import Student
from app.models.verification_attempt import VerificationAttempt


def apply_document_decision(
    attempt: VerificationAttempt,
    student: Student,
    *,
    approved: bool,
    reason: str | None,
    reviewer_id: int,
    reviewed_at: datetime,
) -> None:
    """Record review without changing email-based shopping access."""
    attempt.status = "verified" if approved else "rejected"
    attempt.reviewed_by = reviewer_id
    attempt.reviewed_at = reviewed_at
    attempt.decision_reason = None if approved else reason

    # Option A: supplementary documents cannot grant or revoke shopping access.
