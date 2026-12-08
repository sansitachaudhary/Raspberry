"""
Students' orders and receipts, and the pantry counter's order queue and pickup.

    POST /orders                           place an order (verified students)
    GET  /orders                           my orders, newest first
    GET  /orders/{order_id}
    POST /orders/{order_id}/pay            local demo payment (DEMO_PAYMENTS_ENABLED)
    GET  /orders/{order_id}/receipt        student (own orders) or staff of that pantry
    GET  /admin/orders                     the queue: paid orders to pack and hand over
    GET  /admin/orders/{order_id}
    POST /admin/orders/{order_id}/ready    packed, waiting at the counter
    POST /admin/orders/lookup              what a scanned receipt is for (changes nothing)
    POST /admin/orders/pickup              scan the student's receipt QR to hand over
"""
from fastapi import APIRouter, Depends, Header, Query, Request, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_student, get_current_user, require_roles, require_verified_student
from app.core.listing import Page, PageParams, count_rows
from app.database.connection import get_db
from app.models.student import Student
from app.models.user import User
from app.schemas.order_queue import (
    DemoPaymentRequest,
    DemoPaymentResult,
    OrderView,
    PickupRequest,
    PlaceOrderRequest,
    QueueStatus,
    ReceiptDetail,
)
from app.services import pantry_service as ps
from app.services import pickup_service as pickups
from app.services import student_order_service as student_orders

router = APIRouter(prefix="/orders", tags=["Orders: Receipts"])
staff_router = APIRouter(prefix="/admin/orders", tags=["Staff: Order queue & pickup"])

counter_staff = require_roles(*ps.STAFF_ROLES)   # attendants only see their assigned pantries


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("", response_model=OrderView, status_code=status.HTTP_201_CREATED)
def place_order(
    payload: PlaceOrderRequest,
    idempotency_key: str | None = Header(
        default=None, alias="Idempotency-Key", max_length=255,
        description="Send the same key when retrying, so a retry never creates a second order",
    ),
    db: Session = Depends(get_db),
    student: Student = Depends(require_verified_student),
):
    """Reserves the stock for 10 minutes. Pay within that time or the reservation is released."""
    return student_orders.place_order(db, student, payload, idempotency_key)


@router.get("", response_model=Page[OrderView])
def my_orders(
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    student: Student = Depends(get_current_student),
):
    stmt = student_orders.my_orders_statement(student)
    total = count_rows(db, stmt)
    orders = db.scalars(stmt.offset(page.offset).limit(page.page_size)).all()
    return Page(items=pickups.to_order_views(db, orders), total=total,
                page=page.page, page_size=page.page_size)


@router.get("/{order_id}", response_model=OrderView)
def my_order(
    order_id: int,
    db: Session = Depends(get_db),
    student: Student = Depends(get_current_student),
):
    return pickups.to_order_views(db, [student_orders.own_order(db, student, order_id)])[0]


@router.post("/{order_id}/pay", response_model=DemoPaymentResult)
def pay_demo(
    order_id: int,
    payload: DemoPaymentRequest,
    db: Session = Depends(get_db),
    student: Student = Depends(get_current_student),
):
    """Local demo only: settles the payment without a gateway and issues the receipt."""
    return student_orders.pay_demo(db, student, order_id, payload.payment_method, payload.simulate_success)

@router.post("/{order_id}/cancel", response_model=OrderView)
def cancel_order(
    order_id: int,
    request: Request,
    db: Session = Depends(get_db),
    student: Student = Depends(get_current_student),
):
    """Cancel an order before pickup and release its reserved stock."""
    return student_orders.cancel_order(
        db,
        student,
        order_id,
        ip_address=_ip(request),
    )

@router.get("/{order_id}/receipt", response_model=ReceiptDetail)
def get_receipt(
    order_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The receipt for a paid order. Only the student who placed it gets the pickup QR."""
    return pickups.receipt_detail(db, user, order_id)


@staff_router.get("", response_model=Page[OrderView])
def order_queue(
    pantry_id: int | None = Query(None, gt=0),
    queue_status: QueueStatus | None = Query(
        None, alias="status",
        description="Leave out for the open queue (confirmed and ready, oldest first)",
    ),
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(counter_staff),
):
    stmt = pickups.queue_statement(db, user, pantry_id, queue_status)
    total = count_rows(db, stmt)
    orders = db.scalars(stmt.offset(page.offset).limit(page.page_size)).all()
    return Page(items=pickups.to_order_views(db, orders), total=total,
                page=page.page, page_size=page.page_size)


@staff_router.post("/lookup", response_model=OrderView)
def lookup_receipt(
    payload: PickupRequest,
    db: Session = Depends(get_db),
    user: User = Depends(counter_staff),
):
    """Check a scanned receipt (student, items, status) before handing anything over."""
    return pickups.lookup_receipt(db, user, payload.code, payload.pantry_id)


@staff_router.post("/pickup", response_model=OrderView)
def confirm_pickup(
    payload: PickupRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(counter_staff),
):
    """Hand the order over: redeems the receipt, takes the stock off the shelf and records the sale."""
    return pickups.confirm_pickup(db, user, payload.code, payload.pantry_id, ip_address=_ip(request))


@staff_router.get("/{order_id}", response_model=OrderView)
def get_order(
    order_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(counter_staff),
):
    order = pickups.load_order_for_staff(db, user, order_id)
    return pickups.to_order_views(db, [order])[0]


@staff_router.post("/{order_id}/ready", response_model=OrderView)
def mark_ready(
    order_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(counter_staff),
):
    return pickups.mark_ready(db, user, order_id, ip_address=_ip(request))

@staff_router.post("/{order_id}/cancel", response_model=OrderView)
def staff_cancel_order(
    order_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(counter_staff),
):
    """Allow authorised pantry staff to cancel an order."""
    return pickups.cancel_order_by_staff(
        db,
        user,
        order_id,
        ip_address=_ip(request),
    )
