
from datetime import datetime, timezone
from uuid import uuid4
from app.models.payment_webhook_event import PaymentWebhookEvent
from app.schemas.payment import PaymentWebhookPayload
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.order import Order
from app.models.payment import Payment
from app.services.receipt_service import issue_receipt
from sqlalchemy.exc import IntegrityError

def process_payment(
    db: Session,
    order_id: int,
    payment_method: str,
    simulate_success: bool = True,
) -> Payment:
    """
    Simulate a payment for a pending order.

    A successful payment confirms the order.
    A failed payment leaves the order pending
    until its reservation expires.
    """

    try:
        # Lock the order to prevent a race with reservation expiry.
        order = db.execute(
            select(Order)
            .where(Order.order_id == order_id)
            .with_for_update()
        ).scalar_one_or_none()

        if order is None:
            raise ValueError("Order not found")

        # Only pending orders can be paid.
        if order.status != "pending":
            raise ValueError(
                f"Order cannot be paid because its status is {order.status}"
            )

        # Check reservation expiry.
        now = datetime.now(timezone.utc)

        if (
            order.reservation_expires_at is None
            or order.reservation_expires_at <= now
        ):
            raise ValueError("Order reservation has expired")

        # Prevent another successful payment for this order.
        successful_payment = db.execute(
            select(Payment)
            .where(
                Payment.order_id == order_id,
                Payment.status == "success",
            )
            .with_for_update()
        ).scalar_one_or_none()

        if successful_payment is not None:
            raise ValueError("This order has already been paid")

        # Create a unique simulated transaction ID.
        transaction_id = f"SIM-{uuid4().hex}"

        # Create the payment record.
        payment = Payment(
            order_id=order.order_id,
            amount=order.total_amount,
            payment_method=payment_method,
            transaction_id=transaction_id,
            status="pending",
        )

        db.add(payment)
        db.flush()

        # Simulate the payment gateway response.
        if simulate_success:
            payment.status = "success"
            payment.failure_reason = None

            # Confirm the order after successful payment.
            order.status = "confirmed"

            # The receipt is created in the same transaction as the payment.
            issue_receipt(db, order)

        else:
            payment.status = "failed"
            payment.failure_reason = "Simulated payment failure"

        db.commit()
        db.refresh(payment)

        return payment

    except Exception:
        db.rollback()
        raise


def create_pending_payment(
    db: Session,
    order_id: int,
    payment_method: str,
) -> Payment:
    """Create a payment that awaits gateway confirmation."""

    try:
        order = db.execute(
            select(Order)
            .where(Order.order_id == order_id)
            .with_for_update()
        ).scalar_one_or_none()

        if order is None:
            raise ValueError("Order not found")

        if order.status != "pending":
            raise ValueError(
                f"Order cannot be paid because its status is {order.status}"
            )

        now = datetime.now(timezone.utc)

        if (
            order.reservation_expires_at is None
            or order.reservation_expires_at <= now
        ):
            raise ValueError("Order reservation has expired")

        existing_payment = db.execute(
            select(Payment).where(
                Payment.order_id == order_id,
                Payment.status.in_(["pending", "success"]),
            )
        ).scalar_one_or_none()

        if existing_payment is not None:
            raise ValueError("An active payment already exists for this order")

        payment = Payment(
            order_id=order.order_id,
            amount=order.total_amount,
            payment_method=payment_method,
            transaction_id=f"SIM-{uuid4().hex}",
            status="pending",
        )

        db.add(payment)
        db.commit()
        db.refresh(payment)

        return payment

    except Exception:
        db.rollback()
        raise



def process_payment_webhook(
    db: Session,
    payload: PaymentWebhookPayload,
) -> dict:
    """Process a verified payment webhook with duplicate protection."""

    try:       
        # Read the payment first to identify its related order.
        payment_info = db.execute(
            select(Payment).where(
                Payment.payment_id == payload.payment_id
            )
        ).scalar_one_or_none()

        if payment_info is None:
            raise ValueError("Payment not found")

        # Lock the order first to maintain a consistent lock order.
        order = db.execute(
            select(Order)
            .where(Order.order_id == payment_info.order_id)
            .with_for_update()
        ).scalar_one_or_none()

        if order is None:
            raise ValueError("Order not found")

        # Lock the payment after locking the order.
        payment = db.execute(
            select(Payment)
            .where(Payment.payment_id == payload.payment_id)
            .with_for_update()
        ).scalar_one_or_none()

        if payment is None:
            raise ValueError("Payment not found")

        # Check whether this webhook event was already processed.
        existing_event = db.execute(
            select(PaymentWebhookEvent).where(
                PaymentWebhookEvent.event_id == payload.event_id
            )
        ).scalar_one_or_none()

        if existing_event is not None:
            db.rollback()
            return {
                "message": "Webhook event already processed",
                "status": "duplicate",
            }

        # Lock the related order.
        order = db.execute(
            select(Order)
            .where(Order.order_id == payment.order_id)
            .with_for_update()
        ).scalar_one_or_none()

        if order is None:
            raise ValueError("Order not found")

        # Validate transaction details.
        if payment.transaction_id != payload.transaction_id:
            raise ValueError("Transaction ID does not match")

        if payment.amount != payload.amount:
            raise ValueError("Payment amount does not match")

        if payment.status != "pending":
            raise ValueError("Payment is not pending")

        if order.status != "pending":
            raise ValueError("Order is not pending")

        # Check reservation expiry.
        now = datetime.now(timezone.utc)

        if (
            order.reservation_expires_at is None
            or order.reservation_expires_at <= now
        ):
            raise ValueError("Order reservation has expired")

        # Apply the gateway result.
        if payload.event_type == "payment.succeeded":
            payment.status = "success"
            payment.failure_reason = None
            order.status = "confirmed"
            issue_receipt(db, order)

        elif payload.event_type == "payment.failed":
            payment.status = "failed"
            payment.failure_reason = "Payment failed at gateway"

        # Record the event in the same transaction.
        webhook_event = PaymentWebhookEvent(
            event_id=payload.event_id,
            payment_id=payment.payment_id,
            event_type=payload.event_type,
            processing_status="processed",
            processed_at=now,
        )

        db.add(webhook_event)
        db.commit()

        return {
            "message": "Webhook processed successfully",
            "status": "processed",
        }

    except IntegrityError:
        db.rollback()

        # A concurrent request may have inserted this event first.
        existing_event = db.execute(
            select(PaymentWebhookEvent).where(
                PaymentWebhookEvent.event_id == payload.event_id
            )
        ).scalar_one_or_none()

        if existing_event is not None:
            return {
                "message": "Webhook event already processed",
                "status": "duplicate",
            }

        raise

    except Exception:
        db.rollback()
        raise

