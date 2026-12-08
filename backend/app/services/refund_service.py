
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.order import Order
from app.models.payment import Payment
from app.models.refund import Refund
from app.services.audit import log_action


def process_refund(
    db: Session,
    payment_id: int,
    simulate_success: bool = True,
    user_id: int | None = None,
    ip_address: str | None = None,
) -> Refund:
    """Simulate a refund, allowing failed refunds to be retried."""

    try:
        # Read payment to identify its order.
        payment_info = db.execute(
            select(Payment).where(Payment.payment_id == payment_id)
        ).scalar_one_or_none()

        if payment_info is None:
            raise ValueError("Payment not found")

        # Always lock order before payment.
        order = db.execute(
            select(Order)
            .where(Order.order_id == payment_info.order_id)
            .with_for_update()
        ).scalar_one_or_none()

        if order is None:
            raise ValueError("Order not found")

        payment = db.execute(
            select(Payment)
            .where(Payment.payment_id == payment_id)
            .with_for_update()
        ).scalar_one_or_none()

        if payment is None:
            raise ValueError("Payment not found")

        refund = db.execute(
            select(Refund)
            .where(Refund.payment_id == payment_id)
            .with_for_update()
        ).scalar_one_or_none()

        # A successful refund must never be repeated.
        if refund and refund.status == "success":
            db.commit()
            return refund

        if payment.status == "refunded":
            raise ValueError("Payment is already marked as refunded")

        if payment.status != "success":
            raise ValueError("Only successful payments can be refunded")

        if order.status != "refund_pending":
            raise ValueError("Order is not awaiting a refund")

        # Create a refund record or reuse a previously failed one.
        if refund is None:
            refund = Refund(
                payment_id=payment.payment_id,
                amount=payment.amount,
                status="pending",
            )
            db.add(refund)
            db.flush()
        else:
            refund.status = "pending"
            refund.failure_reason = None
            refund.transaction_id = None

        # Simulate the refund gateway response.
        if simulate_success:
            refund.status = "success"
            refund.transaction_id = f"SIM-REFUND-{uuid4().hex}"
            refund.failure_reason = None

            payment.status = "refunded"
            order.status = "cancelled"

            action = "refund_succeeded"
            description = (
                f"Demo refund successful: payment_id={payment_id}, "
                f"amount={refund.amount}"
            )
        else:
            refund.status = "failed"
            refund.failure_reason = "Simulated refund failure"

            # Keep payment successful and order awaiting refund.
            action = "refund_failed"
            description = (
                f"Demo refund failed: payment_id={payment_id}"
            )

        log_action(
            db,
            action=action,
            entity_type="refund",
            entity_id=refund.refund_id,
            user_id=user_id,
            description=description,
            ip_address=ip_address,
        )

        db.commit()
        db.refresh(refund)
        return refund

    except Exception:
        db.rollback()
        raise
