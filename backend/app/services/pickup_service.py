"""
Pantry operations after payment: the order queue, marking orders ready, and pickup.

    pending --(payment succeeds, receipt issued)--> confirmed
    confirmed --(pantry packs it: mark ready)--> ready
    ready --(student's receipt QR scanned at the counter)--> collected

Pickup is where stock physically leaves the shelf: the reserved units are released,
batches are consumed earliest-expiry first (never expired ones), and a 'sale' entry is
written to the stock ledger, which the replenishment forecast reads.
"""
from collections.abc import Iterable
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.inventory import Inventory
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.payment import Payment
from app.models.receipt import Receipt
from app.models.student import Student
from app.models.user import User
from app.schemas.order_queue import OrderLine, OrderView, ReceiptDetail
from app.services import inventory_service as inv
from app.services import pantry_service as ps
from app.services.audit import log_action
from app.services.receipt_service import qr_payload, token_from_scan
from app.models.inventory_transaction import InventoryTransaction
from app.services.refund_service import process_refund
from app.services.notification_service import notify

OPEN_QUEUE_STATUSES = ("confirmed", "ready")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def order_options():
    return (
        selectinload(Order.items).selectinload(OrderItem.product),
        selectinload(Order.pantry),
        selectinload(Order.student).selectinload(Student.user),
    )


def _lines(order: Order) -> list[OrderLine]:
    return [
        OrderLine(
            product_id=item.product_id,
            product_name=item.product.name if item.product else f"Product {item.product_id}",
            quantity=item.quantity,
            unit_price=item.unit_price,
            subtotal=item.subtotal,
        )
        for item in sorted(order.items, key=lambda i: i.order_item_id)
    ]


def _student_name(order: Order) -> str:
    student = order.student
    return student.user.name if student and student.user else ""


def _latest_payments(db: Session, order_ids: list[int]) -> dict[int, Payment]:
    """The payment that decides each order's payment status: a success if any, else the latest attempt."""
    latest: dict[int, Payment] = {}
    for payment in db.scalars(
        select(Payment).where(Payment.order_id.in_(order_ids)).order_by(Payment.payment_id)
    ):
        current = latest.get(payment.order_id)
        if current is None or current.status != "success":
            latest[payment.order_id] = payment
    return latest


def _payment_status(order: Order, payment: Payment | None) -> str:
    if payment is None:
        return "unpaid"
    return {"success": "paid", "failed": "failed", "refunded": "refunded"}.get(payment.status, "pending")


def to_order_views(db: Session, orders: Iterable[Order]) -> list[OrderView]:
    orders = list(orders)
    if not orders:
        return []
    ids = [o.order_id for o in orders]
    receipts = {r.order_id: r for r in db.scalars(select(Receipt).where(Receipt.order_id.in_(ids)))}
    payments = _latest_payments(db, ids)
    collector_ids = {r.redeemed_by for r in receipts.values() if r.redeemed_by}
    collectors = dict(
        db.execute(select(User.user_id, User.name).where(User.user_id.in_(collector_ids))).all()
    ) if collector_ids else {}

    result = []
    for order in orders:
        receipt = receipts.get(order.order_id)
        payment = payments.get(order.order_id)
        result.append(OrderView(
            order_id=order.order_id,
            status=order.status,
            pantry_id=order.pantry_id,
            pantry_name=order.pantry.name if order.pantry else "",
            pantry_location=order.pantry.location if order.pantry else None,
            student_name=_student_name(order),
            enrollment_number=order.student.enrollment_number if order.student else "",
            receipt_number=receipt.receipt_number if receipt else None,
            subtotal=order.subtotal,
            discount_amount=order.discount_amount,
            tax_amount=order.tax_amount,
            total_amount=order.total_amount,
            item_count=sum(item.quantity for item in order.items),
            payment_status=_payment_status(order, payment),
            payment_method=payment.payment_method if payment else None,
            transaction_id=payment.transaction_id if payment else None,
            created_at=order.created_at,
            reservation_expires_at=order.reservation_expires_at,
            ready_at=order.ready_at,
            collected_at=order.collected_at,
            collected_by=receipt.redeemed_by if receipt else None,
            collected_by_name=collectors.get(receipt.redeemed_by) if receipt and receipt.redeemed_by else None,
            items=_lines(order),
        ))
    return result


def load_order_view(db: Session, order_id: int) -> OrderView:
    order = db.execute(
        select(Order).where(Order.order_id == order_id).options(*order_options())
        .execution_options(populate_existing=True)
    ).scalar_one()
    return to_order_views(db, [order])[0]


def load_order_for_staff(db: Session, user: User, order_id: int) -> Order:
    order = db.execute(
        select(Order).where(Order.order_id == order_id).options(*order_options())
    ).scalar_one_or_none()
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    ps.ensure_can_manage_pantry(db, user, order.pantry_id)
    return order


def queue_statement(db: Session, user: User, pantry_id: int | None, queue_status: str | None):
    stmt = select(Order).options(*order_options())
    allowed = ps.managed_pantry_ids(db, user)
    if allowed is not None:
        stmt = stmt.where(Order.pantry_id.in_(allowed))
    if pantry_id is not None:
        stmt = stmt.where(Order.pantry_id == pantry_id)
    if queue_status is None:
        # The open queue: paid orders still to hand over, oldest first.
        stmt = stmt.where(Order.status.in_(OPEN_QUEUE_STATUSES)).order_by(Order.created_at, Order.order_id)
    elif queue_status == "collected":
        stmt = stmt.where(Order.status == "collected").order_by(Order.collected_at.desc(), Order.order_id.desc())
    else:
        stmt = stmt.where(Order.status == queue_status).order_by(Order.created_at, Order.order_id)
    return stmt


def _lock_order(db: Session, order_id: int) -> Order:
    order = db.execute(
        select(Order).where(Order.order_id == order_id).with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    return order


def mark_ready(db: Session, user: User, order_id: int, ip_address: str | None = None) -> OrderView:
    try:
        order = _lock_order(db, order_id)
        ps.ensure_can_manage_pantry(db, user, order.pantry_id)
        if order.status == "ready":
            db.rollback()                      # already ready: nothing to change
            return load_order_view(db, order_id)
        if order.status != "confirmed":
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Only paid orders can be marked ready (this order is {order.status})",
            )
        order.status = "ready"
        order.ready_at = _now()
        log_action(db, action="order_ready", entity_type="order", entity_id=order.order_id,
                   user_id=user.user_id, ip_address=ip_address)
        notify(db, order.student.user_id, "order_ready", "Order ready for collection",
               f"Order reference #{order.order_id} is ready for collection at {order.pantry.name}.",
               "order", order.order_id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return load_order_view(db, order_id)

def cancel_order_by_staff(
    db: Session,
    user: User,
    order_id: int,
    ip_address: str | None = None,
) -> OrderView:
    """Allow authorised pantry staff to cancel an order before pickup."""

    try:
        # Lock the order first to prevent concurrent pickup or cancellation.
        order = _lock_order(db, order_id)

        # Verify that this staff member manages the order's pantry.
        ps.ensure_can_manage_pantry(db, user, order.pantry_id)

        if order.status not in ("confirmed", "ready"):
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
                "A payment is still pending.",
            )

        successful_payment = next(
            (payment for payment in payments if payment.status == "success"),
            None,
        )

        # Lock the receipt.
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
                    notes="Stock released after staff cancellation",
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
            action="order_cancelled_by_staff",
            entity_type="order",
            entity_id=order.order_id,
            user_id=user.user_id,
            description=f"Staff cancelled order; previous status={previous_status}",
            ip_address=ip_address,
        )

        db.commit()

        # Process refund after cancellation is committed.
        if successful_payment:
            process_refund(
                db=db,
                payment_id=successful_payment.payment_id,
                simulate_success=True,
                user_id=user.user_id,
                ip_address=ip_address,
            )

    except Exception:
        db.rollback()
        raise

    return load_order_view(db, order_id)
def _token_or_422(code: str) -> str:
    token = token_from_scan(code)
    if not token:
        raise HTTPException(422, "Scan the receipt QR code shown by the student")
    return token


def lookup_receipt(db: Session, user: User, code: str, counter_pantry_id: int | None = None) -> OrderView:
    """What the counter sees after scanning, before handing anything over. Changes nothing."""
    token = _token_or_422(code)
    order_id = db.execute(select(Receipt.order_id).where(Receipt.qr_code_token == token)).scalar_one_or_none()
    if order_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No receipt matches this code")
    order = load_order_for_staff(db, user, order_id)
    if counter_pantry_id is not None and counter_pantry_id != order.pantry_id:
        raise HTTPException(status.HTTP_409_CONFLICT, f"This receipt is for {order.pantry.name}, not this pantry")
    return to_order_views(db, [order])[0]


def confirm_pickup(
    db: Session,
    user: User,
    code: str,
    counter_pantry_id: int | None = None,
    ip_address: str | None = None,
) -> OrderView:
    token = _token_or_422(code)

    try:
        found = db.execute(select(Receipt.order_id).where(Receipt.qr_code_token == token)).scalar_one_or_none()
        if found is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No receipt matches this code")

        # Lock the order first, then its receipt: the same order the payment flow uses.
        order = _lock_order(db, found)
        receipt = db.execute(
            select(Receipt).where(Receipt.order_id == order.order_id).with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one()

        ps.ensure_can_manage_pantry(db, user, order.pantry_id)
        if counter_pantry_id is not None and counter_pantry_id != order.pantry_id:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"This receipt is for {order.pantry.name}, not this pantry",
            )
        if receipt.redemption_status == "redeemed":
            when = receipt.redeemed_at.isoformat() if receipt.redeemed_at else "earlier"
            raise HTTPException(status.HTTP_409_CONFLICT, f"{receipt.receipt_number} was already collected ({when})")
        if receipt.redemption_status == "void":
            raise HTTPException(status.HTTP_409_CONFLICT, f"{receipt.receipt_number} has been cancelled")
        if order.status == "confirmed":
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This order is still being packed. Mark it ready before handing it over.",
            )
        if order.status != "ready":
            raise HTTPException(status.HTTP_409_CONFLICT, f"This order can't be collected (it is {order.status})")

        now = _now()
        items = db.scalars(
            select(OrderItem).where(OrderItem.order_id == order.order_id)
            .options(selectinload(OrderItem.product))
        ).all()
        # Lock stock rows in a fixed order, like order creation does, to avoid deadlocks.
        inventory_rows = db.scalars(
            select(Inventory)
            .where(Inventory.pantry_id == order.pantry_id,
                   Inventory.product_id.in_([item.product_id for item in items]))
            .order_by(Inventory.inventory_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        by_product = {row.product_id: row for row in inventory_rows}

        for item in sorted(items, key=lambda i: i.product_id):
            name = item.product.name if item.product else f"Product {item.product_id}"
            inventory = by_product.get(item.product_id)
            if inventory is None or inventory.reserved_quantity < item.quantity:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"Stock records for {name} don't show this order's reservation. Check the inventory.",
                )
            taken = inv.consume_fefo(db, inventory.inventory_id, item.quantity, skip_expired=True, now=now)
            if taken < item.quantity:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"Only {taken} of {item.quantity} {name} on the shelf are within their expiry date. "
                    "Expired goods can't be handed over: restock this item first.",
                )
            inventory.reserved_quantity -= item.quantity
            inv.record_movement(
                db, inventory, "sale", -item.quantity,
                user_id=user.user_id,
                reference=str(order.order_id),
                notes=f"Collected with {receipt.receipt_number}",
            )

        receipt.redemption_status = "redeemed"
        receipt.redeemed_at = now
        receipt.redeemed_by = user.user_id
        order.status = "collected"
        order.collected_at = now
        log_action(db, action="order_collected", entity_type="order", entity_id=order.order_id,
                   user_id=user.user_id, ip_address=ip_address,
                   description=f"Receipt {receipt.receipt_number} scanned at the counter")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return load_order_view(db, order.order_id)


def receipt_detail(db: Session, user: User, order_id: int) -> ReceiptDetail:
    order = db.execute(
        select(Order).where(Order.order_id == order_id).options(*order_options())
    ).scalar_one_or_none()
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")

    is_owner = False
    if user.role == "student":
        # Someone else's order looks the same as a missing one.
        if user.student is None or order.student_id != user.student.student_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
        is_owner = True
    elif user.role in ps.STAFF_ROLES:
        ps.ensure_can_manage_pantry(db, user, order.pantry_id)
    else:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission for this action")

    receipt = db.execute(select(Receipt).where(Receipt.order_id == order.order_id)).scalar_one_or_none()
    if receipt is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "This order has no receipt yet: a receipt is issued when payment succeeds",
        )
    payment = db.execute(
        select(Payment)
        .where(Payment.order_id == order.order_id, Payment.status == "success")
        .order_by(Payment.payment_id.desc())
        .limit(1)
    ).scalar_one_or_none()

    return ReceiptDetail(
        receipt_id=receipt.receipt_id,
        receipt_number=receipt.receipt_number,
        order_id=order.order_id,
        redemption_status=receipt.redemption_status,
        issued_at=receipt.issued_at,
        redeemed_at=receipt.redeemed_at,
        qr_payload=qr_payload(receipt) if is_owner and receipt.redemption_status == "unused" else None,
        order_status=order.status,
        pantry_id=order.pantry_id,
        pantry_name=order.pantry.name if order.pantry else "",
        pantry_code=order.pantry.code if order.pantry else None,
        student_name=_student_name(order),
        enrollment_number=order.student.enrollment_number if order.student else "",
        payment_method=payment.payment_method if payment else None,
        transaction_id=payment.transaction_id if payment else None,
        items=_lines(order),
        subtotal=order.subtotal,
        discount_amount=order.discount_amount,
        tax_amount=order.tax_amount,
        total_amount=order.total_amount,
        ready_at=order.ready_at,
        collected_at=order.collected_at,
    )
