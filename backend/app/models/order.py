from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    ForeignKey,
    Numeric
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from sqlalchemy import CheckConstraint
from app.database.base import Base


class Order(Base):
    __tablename__ = "orders"
    
    __table_args__ = (
        CheckConstraint(
            "subtotal >= 0 AND discount_amount >= 0 "
            "AND tax_amount >= 0 AND total_amount >= 0",
            name="ck_order_amounts_nonnegative"
        ),
    )

    order_id = Column(
        Integer,
        primary_key=True,
        index=True
    )

    student_id = Column(
        Integer,
        ForeignKey("students.student_id"),
        nullable=False
    )

    pantry_id = Column(
        Integer,
        ForeignKey("pantries.pantry_id"),
        nullable=False
    )

    idempotency_key = Column(
        String(255),
        nullable=True,
        unique=True
    )

    subtotal = Column(
        Numeric(10, 2),
        nullable=False
    )

    discount_amount = Column(
        Numeric(10, 2),
        nullable=False,
        default=0
    )

    tax_amount = Column(
        Numeric(10, 2),
        nullable=False,
        default=0
    )

    total_amount = Column(
        Numeric(10, 2),
        nullable=False
    )

    status = Column(
        String(30),
        nullable=False,
        default="pending"
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )

    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now()
    )

    # Set when the pantry has packed the order and it is waiting at the counter.
    ready_at = Column(
        DateTime(timezone=True),
        nullable=True
    )

    collected_at = Column(
        DateTime(timezone=True),
        nullable=True
    )
    
    reservation_expires_at = Column(
        DateTime(timezone=True),
        nullable=True
    )

    student = relationship("Student")
    pantry = relationship("Pantry")

    items = relationship(
        "OrderItem",
        back_populates="order",
        cascade="all, delete-orphan"
    )