from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    ForeignKey,
    CheckConstraint
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database.base import Base


class Receipt(Base):
    __tablename__ = "receipts"
    
    __table_args__ = (
        CheckConstraint(
            "redemption_status IN ('unused', 'redeemed', 'void')",
            name="ck_receipt_redemption_status"
        ),
        CheckConstraint(
            "(redemption_status = 'unused' "
            "AND redeemed_at IS NULL "
            "AND redeemed_by IS NULL) OR "
            "(redemption_status = 'redeemed' "
            "AND redeemed_at IS NOT NULL "
            "AND redeemed_by IS NOT NULL) OR "
            "(redemption_status = 'void')",
            name="ck_receipt_redemption_consistency"
        ),
        CheckConstraint(
            "sequence_number > 0",
            name="ck_receipt_sequence_positive"
        ),
    )

    receipt_id = Column(Integer, primary_key=True, index=True)

    order_id = Column(
        Integer,
        ForeignKey("orders.order_id"),
        nullable=False,
        unique=True
    )

    receipt_number = Column(
        String(100),
        nullable=False,
        unique=True
    )

    # Gap-free running number behind receipt_number (RCPT-000001 -> 1).
    sequence_number = Column(
        Integer,
        nullable=False,
        unique=True
    )

    qr_code_token = Column(
        String(255),
        nullable=False,
        unique=True
    )

    redemption_status = Column(
        String(30),
        nullable=False,
        default="unused"
    )

    issued_at = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )

    redeemed_at = Column(DateTime(timezone=True), nullable=True)

    redeemed_by = Column(
        Integer,
        ForeignKey("users.user_id"),
        nullable=True
    )

    order = relationship("Order")
    attendant = relationship("User")