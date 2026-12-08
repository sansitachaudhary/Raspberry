from sqlalchemy.sql import expression

from sqlalchemy import(
    Column,
    Integer,
    Boolean,
    String,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    CheckConstraint
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database.base import Base


class Student(Base):
    __tablename__ = "students"

    __table_args__ = (
        UniqueConstraint(
            "university_id",
            "enrollment_number",
            name="uq_student_university_enrollment"
        ),
        CheckConstraint(
            "verification_status IN "
            "('pending', 'verified', 'rejected', 'under_review', 'expired')",
            name="ck_student_verification_status"
        ),
        CheckConstraint(
            "verification_attempts >= 0",
            name="ck_student_verification_attempts"
        ),
    )

    student_id = Column(
        Integer,
        primary_key=True,
        index=True
    )

    user_id = Column(
        Integer,
        ForeignKey("users.user_id"),
        nullable=False,
        unique=True
    )

    university_id = Column(
        Integer,
        ForeignKey("universities.university_id"),
        nullable=False
    )

    hostel_id = Column(
        Integer,
        ForeignKey("hostels.hostel_id"),
        nullable=True
    )

    enrollment_number = Column(
        String(100),
        nullable=False
    )

    verification_status = Column(
        String(30),
        nullable=False,
        default="pending"
    )

    verification_method = Column(
        String(50),
        nullable=True
    )

    verification_valid_until = Column(
        DateTime(timezone=True),
        nullable=True
    )

    verified_at = Column(
        DateTime(timezone=True),
        nullable=True
    )

    review_notes = Column(
        String(500),
        nullable=True
    )

    verification_attempts = Column(
        Integer,
        nullable=False,
        default=0
    )

    email_otp_failed_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    email_otp_locked_until = Column(DateTime(timezone=True), nullable=True)
    
    
    institutional_email_verified = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default=expression.false(),   # existing rows get FALSE in the migration
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )

    user = relationship(
        "User",
        back_populates="student"
    )

    university = relationship(
        "University",
        back_populates="students"
    )

    hostel = relationship(
        "Hostel",
        back_populates="students"
    )
