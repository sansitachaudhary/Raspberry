
from datetime import datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


# Schema for student registration
class StudentCreate(BaseModel):
    university_id: int = Field(gt=0)
    hostel_id: int | None = Field(default=None, gt=0)
    enrollment_number: str = Field(min_length=2, max_length=100)

    @field_validator("enrollment_number")
    @classmethod
    def validate_enrollment_number(cls, value: str) -> str:
        value = value.strip()

        if len(value) < 2:
            raise ValueError("Enrollment number is too short")

        return value


# Schema for updating student verification
class StudentVerificationUpdate(BaseModel):
    verification_status: Literal[
        "pending",
        "verified",
        "rejected",
        "under_review",
        "expired",
    ]
    verification_method: str | None = None
    verification_valid_until: datetime | None = None
    review_notes: str | None = Field(default=None, max_length=500)


# Schema for returning student information
class StudentResponse(BaseModel):
    student_id: int
    user_id: int
    university_id: int
    hostel_id: int | None
    enrollment_number: str
    verification_status: str
    verification_method: str | None
    verification_valid_until: datetime | None
    verified_at: datetime | None
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)

class StudentProfile(BaseModel):
    student_id: int
    university_id: int
    hostel_id: int | None
    enrollment_number: str
    verification_status: str
    verification_method: str | None
    verification_valid_until: datetime | None
    institutional_email_verified: bool
    rejection_reason: str | None = None

    @classmethod
    def from_student(cls, student) -> "StudentProfile":
        return cls(
            student_id=student.student_id,
            university_id=student.university_id,
            hostel_id=student.hostel_id,
            enrollment_number=student.enrollment_number,
            verification_status=student.verification_status,
            verification_method=student.verification_method,
            verification_valid_until=student.verification_valid_until,
            institutional_email_verified=student.institutional_email_verified,
            # review_notes are reviewer notes; only show them to the student when rejected
            rejection_reason=student.review_notes if student.verification_status == "rejected" else None,
        )


class StudentStatusResponse(BaseModel):
    status: str
    rejection_reason: str | None = None
    institutional_email_verified: bool
    verification_method: str | None = None
    valid_until: datetime | None = None
    attempts_used: int
    attempts_remaining: int
    # Document review is supplemental and independent from email-based access.
    document_review_status: Literal["under_review", "verified", "rejected"] | None = None
    document_rejection_reason: str | None = None
    document_submitted_at: datetime | None = None

class EmailOtpRequestResponse(BaseModel):
    message: str
    sent_to: str                   # masked, e.g. a*****@gbu.ac.in
    expires_in_seconds: int
    dev_otp: str | None = None     # ONLY filled when EMAIL_DEBUG=True


class EmailOtpConfirmRequest(BaseModel):
    otp: str = Field(pattern=r"^\d{6}$", description="6-digit code from the email")

<<<<<<< Updated upstream
class IdCardVerificationResponse(BaseModel):
    status: str                    # verified | under_review | rejected
    message: str
    match_score: float | None = None
    attempts_remaining: int    
=======

class VerificationDocumentSubmissionResponse(BaseModel):
    attempt_id: int
    status: Literal["under_review"]
    submitted_at: datetime | None
    message: str


class StudentDocumentReviewItem(BaseModel):
    attempt_id: int
    student_id: int
    student_name: str
    student_email: str
    university_name: str
    enrollment_number: str
    status: Literal["under_review"]
    submitted_at: datetime | None


class StudentDocumentReviewDecision(BaseModel):
    decision: Literal["approve", "reject"]
    rejection_reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_rejection_reason(self):
        if self.decision == "reject" and not (self.rejection_reason or "").strip():
            raise ValueError("A rejection reason is required")
        if self.rejection_reason is not None:
            self.rejection_reason = self.rejection_reason.strip() or None
        return self


class StudentDocumentReviewResult(BaseModel):
    attempt_id: int
    document_review_status: Literal["verified", "rejected"]
    student_verification_status: str
    institutional_email_verified: bool
    reviewed_at: datetime
>>>>>>> Stashed changes
