from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, PrimaryKeyConstraint
from sqlalchemy.sql import func

from app.database.base import Base


class AdminUniversityAssignment(Base):
    """Trusted database-backed scope assignments for analytics administrators."""

    __tablename__ = "admin_university_assignments"
    __table_args__ = (
        PrimaryKeyConstraint("admin_user_id", "university_id", name="pk_admin_university_assignments"),
        Index("ix_admin_university_assignments_university_id", "university_id"),
    )

    admin_user_id = Column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    university_id = Column(
        Integer,
        ForeignKey("universities.university_id", ondelete="CASCADE"),
        nullable=False,
    )
    assigned_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
