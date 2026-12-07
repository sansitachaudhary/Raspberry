"""
A student's own orders: place one, list them, view one, and (local demo only) pay for it.

Order creation and payment reuse order_service.create_order and payment_service.process_payment,
so stock reservation, idempotency and receipt numbering behave exactly as they do elsewhere.
"""
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.order import Order
from app.models.pantry import Pantry
from app.models.payment import Payment
from app.models.student import Student
from app.schemas.order_queue import DemoPaymentResult, OrderView, PlaceOrderRequest
from app.schemas.payment import PaymentResponse
from app.services import pantry_service as ps
from app.services.order_service import create_order
from app.services.payment_service import process_payment
from app.services.pickup_service import order_options, load_order_view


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
