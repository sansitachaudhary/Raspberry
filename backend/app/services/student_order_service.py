"""
A student's own orders: place one, list them, view one, and (local demo only) pay for it.

Order creation and payment reuse order_service.create_order and payment_service.process_payment,
so stock reservation, idempotency and receipt numbering behave exactly as they do elsewhere.
"""
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.inventory import Inventory
from app.models.inventory_transaction import InventoryTransaction
from app.models.order import Order
from app.models.pantry import Pantry
from app.models.payment import Payment
from app.models.receipt import Receipt
from app.models.student import Student
from app.schemas.order_queue import DemoPaymentResult, OrderView, PlaceOrderRequest
from app.schemas.payment import PaymentResponse
from app.services import pantry_service as ps
from app.services.audit import log_action
from app.services.order_service import create_order
from app.services.payment_service import process_payment
from app.services.pickup_service import order_options, load_order_view
from app.services.refund_service import process_refund

def _bad_request(exc: ValueError) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


def own_order(db: Session, student: Student, order_id: int) -> Order:
    order = db.execute(
        select(Order).where(Order.order_id == order_id).options(*order_options())
    ).scalar_one_or_none()
    # Someone else's order looks the same as a missing one.
    if order is None or order.student_id != student.student_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    return order


def my_orders_statement(student: Student):
    return (
        select(Order)
        .where(Order.student_id == student.student_id)
        .options(*order_options())
        .order_by(Order.created_at.desc(), Order.order_id.desc())
    )


def place_order(
    db: Session,
    student: Student,
    payload: PlaceOrderRequest,
    idempotency_key: str | None,
) -> OrderView:
    pantry = db.get(Pantry, payload.pantry_id)
    if pantry is None or pantry.university_id != student.university_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pantry not found")
    if not ps.is_pantry_open(pantry):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{pantry.name} is closed right now")
    try:
        order = create_order(
            db,
            student.student_id,
            pantry.pantry_id,
            payload.items,
            idempotency_key=idempotency_key,
            promo_code=payload.promo_code,
        )
    except ValueError as exc:
        raise _bad_request(exc)
    return load_order_view(db, order.order_id)


def pay_demo(
    db: Session,
    student: Student,
    order_id: int,
    payment_method: str,
    simulate_success: bool,
) -> DemoPaymentResult:
    if not settings.DEMO_PAYMENTS_ENABLED:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Demo payments are turned off on this server (DEMO_PAYMENTS_ENABLED)",
        )
    own_order(db, student, order_id)
    try:
        payment = process_payment(db, order_id, payment_method, simulate_success=simulate_success)
    except ValueError as exc:
        raise _bad_request(exc)
    payment = db.get(Payment, payment.payment_id, populate_existing=True)
    return DemoPaymentResult(
        payment=PaymentResponse.model_validate(payment),
        order=load_order_view(db, order_id),
    )

def cancel_order(
    db: Session,
    student: Student,
    order_id: int,
    ip_address: str | None = None,
) -> OrderView:


    try:
        # Lock the order to prevent concurrent cancellation or pickup.
        order = db.execute(
            select(Order)
            .where(Order.order_id == order_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()

        if order is None or order.student_id != student.student_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")

        if order.status not in ("pending", "confirmed", "ready"):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Order cannot be cancelled because its status is {order.status}",
            )

        # Lock payment records.
        payments = db.scalars(
            select(Payment)
            .where(Payment.order_id == order_id)
            .order_by(Payment.payment_id)
            .with_for_update()
        ).all()

        if any(payment.status == "pending" for payment in payments):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "A payment is still pending. Please wait for its result before cancelling.",
            )

        successful_payment = next(
            (payment for payment in payments if payment.status == "success"),
            None,
        )

        # Lock and invalidate an existing receipt.
        receipt = db.execute(
            select(Receipt)
            .where(Receipt.order_id == order_id)
            .with_for_update()
        ).scalar_one_or_none()

        if receipt and receipt.redemption_status == "redeemed":
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This order has already been collected.",
            )

        # Lock inventory rows in a consistent order.
        items = order.items
        product_ids = sorted(item.product_id for item in items)

        inventory_rows = db.scalars(
            select(Inventory)
            .where(
                Inventory.pantry_id == order.pantry_id,
                Inventory.product_id.in_(product_ids),
            )
            .order_by(Inventory.inventory_id)
            .with_for_update()
        ).all()

        inventory_by_product = {
            inventory.product_id: inventory
            for inventory in inventory_rows
        }

        for item in items:
            inventory = inventory_by_product.get(item.product_id)

            if inventory is None or inventory.reserved_quantity < item.quantity:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"Reserved stock is insufficient for product {item.product_id}.",
                )

            inventory.reserved_quantity -= item.quantity
            inventory.available_quantity += item.quantity

            db.add(
                InventoryTransaction(
                    inventory_id=inventory.inventory_id,
                    transaction_type="reservation_release",
                    quantity_change=item.quantity,
                    reference=str(order.order_id),
                    notes="Stock released after student cancellation",
                )
            )

        if receipt:
            receipt.redemption_status = "void"

        previous_status = order.status
        order.status = (
            "refund_pending" if successful_payment else "cancelled"
        )

        log_action(
            db,
            action="order_cancelled",
            entity_type="order",
            entity_id=order.order_id,
            user_id=student.user_id,
            description=f"Order cancelled; previous status={previous_status}",
            ip_address=ip_address,
        )

        db.commit()

        # Process the refund after cancellation is committed.
        if successful_payment:
            process_refund(
                db=db,
                payment_id=successful_payment.payment_id,
                simulate_success=True,
                user_id=student.user_id,
                ip_address=ip_address,
            )

    except Exception:
        db.rollback()
        raise

    return load_order_view(db, order_id)