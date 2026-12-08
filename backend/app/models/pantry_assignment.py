"""Which pantries an attendant works at. An attendant sees and runs only these pantries."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.sql import func

from app.database.base import Base


class PantryAssignment(Base):
    __tablename__ = "pantry_assignments"

    __table_args__ = (
        UniqueConstraint("user_id", "pantry_id", name="uq_pantry_assignment_user_pantry"),
    )

    assignment_id = Column(Integer, primary_key=True)

    user_id = Column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    pantry_id = Column(
        Integer,
        ForeignKey("pantries.pantry_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    assigned_by = Column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )

    assigned_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
