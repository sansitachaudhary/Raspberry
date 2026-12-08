
from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    ForeignKey,
    Numeric,
    CheckConstraint,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.database.base import Base


class Refund(Base):
    __tablename__ = "refunds"

    __table_args__ = (
        CheckConstraint(
            "amount > 0",
            name="ck_refund_amount_positive",
        ),
        CheckConstraint(
            "status IN ('pending', 'success', 'failed')",
            name="ck_refund_status",
        ),
        UniqueConstraint(
            "payment_id",
            name="uq_refund_payment_id",
        ),
    )

    refund_id = Column(Integer, primary_key=True, index=True)

    payment_id = Column(
        Integer,
        ForeignKey("payments.payment_id"),
        nullable=False,
    )

    amount = Column(Numeric(10, 2), nullable=False)

    status = Column(String(30), nullable=False, default="pending")

    transaction_id = Column(String(255), nullable=True, unique=True)

    failure_reason = Column(String(500), nullable=True)

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
