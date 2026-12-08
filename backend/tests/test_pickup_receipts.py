"""
Pantry operations and receipts: receipts issued on payment, the order queue,
mark ready, and pickup by scanning the receipt QR.

Needs the Postgres database from .env. Every test runs inside a transaction
that is rolled back, so nothing is left behind.

Run:  cd backend && pytest tests/test_pickup_receipts.py -v
"""
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user
from app.database.connection import engine, get_db
from app.main import app
from app.models.inventory import Inventory
from app.models.inventory_batch import InventoryBatch
from app.models.inventory_transaction import InventoryTransaction
from app.models.order import Order
from app.models.pantry import Pantry
from app.models.pantry_assignment import PantryAssignment
from app.models.product import Product
from app.models.receipt import Receipt
from app.models.student import Student
from app.models.university import University
from app.models.user import User
from app.schemas.payment import PaymentWebhookPayload
from app.services import inventory_service as inv
from app.services import receipt_service
from app.services.order_service import create_order
from app.models.payment import Payment
from app.models.refund import Refund
from app.services.payment_service import (
    create_pending_payment,
    process_payment,
    process_payment_webhook,
)

API = "/api/v1"


@pytest.fixture
def db():
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


def _user(db, uid, name, role):
    user = User(name=name, email=f"{role}-{name.split()[0].lower()}-{uid.lower()}@example.com",
                password_hash="x", role=role)
    db.add(user)
    db.flush()
    return user


def _student(db, uid, university, name):
    user = _user(db, uid, name, "student")
    student = Student(user_id=user.user_id, university_id=university.university_id,
                      enrollment_number=f"ENR-{name.split()[0]}-{uid}", verification_status="verified",
                      verification_valid_until=datetime.now(timezone.utc) + timedelta(days=30))
    db.add(student)
    db.flush()
    return user, student


@pytest.fixture
def shop(db):
    uid = uuid4().hex[:8].upper()
    university = University(name=f"Pickup Test University {uid}")
    db.add(university)
    db.flush()

    admin = _user(db, uid, "Asha Admin", "admin")
    manager = _user(db, uid, "Manoj Manager", "pantry_manager")
    attendant = _user(db, uid, "Ravi Attendant", "attendant")
    student_user, student = _student(db, uid, university, "Priya Student")
    other_user, other_student = _student(db, uid, university, "Kabir Student")

    pantry = Pantry(university_id=university.university_id, code=f"PK-{uid}", name="Hostel Pantry",
                    qr_token=f"pk-tok-{uid}", is_active=True)
    library = Pantry(university_id=university.university_id, code=f"LB-{uid}", name="Library Pantry",
                     qr_token=f"lb-tok-{uid}", is_active=True)
    noodles = Product(name=f"Noodles {uid}", category="Instant noodles", is_active=True)
    juice = Product(name=f"Juice {uid}", category="Beverages", is_active=True)
    db.add_all([pantry, library, noodles, juice])
    db.flush()
    # Pantry managers only run the pantries they're assigned to; this one runs both.
    db.add_all([PantryAssignment(user_id=manager.user_id, pantry_id=pantry.pantry_id),
                PantryAssignment(user_id=manager.user_id, pantry_id=library.pantry_id)])

    inv_noodles = Inventory(pantry_id=pantry.pantry_id, product_id=noodles.product_id,
                            selling_price=Decimal("15.00"), available_quantity=0, reserved_quantity=0,
                            reorder_level=2)
    inv_juice = Inventory(pantry_id=pantry.pantry_id, product_id=juice.product_id,
                          selling_price=Decimal("30.00"), available_quantity=0, reserved_quantity=0,
                          reorder_level=2)
    db.add_all([inv_noodles, inv_juice])
    db.flush()
    inv.stock_in(db, inv_noodles, quantity=10, expiry_date=date.today() + timedelta(days=60), user_id=None)
    inv.stock_in(db, inv_juice, quantity=5, expiry_date=date.today() + timedelta(days=30), user_id=None)
    db.commit()

    return SimpleNamespace(
        uid=uid, university=university, admin=admin, manager=manager, attendant=attendant,
        student_user=student_user, student=student, other_user=other_user, other_student=other_student,
        pantry=pantry, library=library, noodles=noodles, juice=juice,
        inv_noodles=inv_noodles, inv_juice=inv_juice,
    )


def _place_order(db, shop, noodles=2, juice=1, student=None) -> Order:
    items = []
    if noodles:
        items.append(SimpleNamespace(product_id=shop.noodles.product_id, quantity=noodles))
    if juice:
        items.append(SimpleNamespace(product_id=shop.juice.product_id, quantity=juice))
    return create_order(db, (student or shop.student).student_id, shop.pantry.pantry_id, items)


def _paid_order(db, shop, **kwargs) -> Order:
    order = _place_order(db, shop, **kwargs)
    process_payment(db, order.order_id, "upi")
    return order


def _receipt(db, order_id) -> Receipt | None:
    return db.execute(
        select(Receipt).where(Receipt.order_id == order_id).execution_options(populate_existing=True)
    ).scalar_one_or_none()


def _fresh(db, model, pk):
    return db.get(model, pk, populate_existing=True)


@contextmanager
def api_as(db, user):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


# ---------- Receipts are issued when payment succeeds ----------

def test_successful_payment_issues_receipt(db, shop):
    order = _paid_order(db, shop)
    receipt = _receipt(db, order.order_id)

    assert receipt is not None
    assert re.fullmatch(r"RCPT-\d{6,}", receipt.receipt_number)
    assert receipt.receipt_number == receipt_service.format_receipt_number(receipt.sequence_number)
    assert receipt.redemption_status == "unused"
    assert len(receipt.qr_code_token) >= 20
    assert _fresh(db, Order, order.order_id).status == "confirmed"


def test_receipt_numbers_follow_payment_order(db, shop):
    first = _receipt(db, _paid_order(db, shop, noodles=1, juice=0).order_id)
    second = _receipt(db, _paid_order(db, shop, noodles=1, juice=0).order_id)
    third = _receipt(db, _paid_order(db, shop, noodles=0, juice=1).order_id)

    assert second.sequence_number == first.sequence_number + 1
    assert third.sequence_number == second.sequence_number + 1
    assert third.receipt_number == receipt_service.format_receipt_number(first.sequence_number + 2)
    assert len({first.qr_code_token, second.qr_code_token, third.qr_code_token}) == 3


def test_failed_payment_issues_no_receipt(db, shop):
    order = _place_order(db, shop)
    process_payment(db, order.order_id, "card", simulate_success=False)

    assert _receipt(db, order.order_id) is None
    assert _fresh(db, Order, order.order_id).status == "pending"


def test_gateway_webhook_success_issues_receipt(db, shop):
    order = _place_order(db, shop)
    payment = create_pending_payment(db, order.order_id, "upi")
    assert _receipt(db, order.order_id) is None           # nothing until the gateway confirms

    process_payment_webhook(db, PaymentWebhookPayload(
        event_id=f"evt-{uuid4().hex}", event_type="payment.succeeded", payment_id=payment.payment_id,
        transaction_id=payment.transaction_id, amount=payment.amount,
    ))
    assert _receipt(db, order.order_id) is not None


def test_issue_receipt_returns_the_existing_one(db, shop):
    order = _paid_order(db, shop)
    existing = _receipt(db, order.order_id)
    again = receipt_service.issue_receipt(db, _fresh(db, Order, order.order_id))
    db.commit()

    assert again.receipt_id == existing.receipt_id
    assert db.scalar(select(func.count()).select_from(Receipt).where(Receipt.order_id == order.order_id)) == 1


def test_scan_text_accepts_qr_payload_or_bare_token():
    assert receipt_service.token_from_scan("SCP-RECEIPT:abc123") == "abc123"
    assert receipt_service.token_from_scan("  scp-receipt:abc123 ") == "abc123"
    assert receipt_service.token_from_scan("abc123") == "abc123"


# ---------- GET /orders/{id}/receipt ----------

def test_student_gets_own_receipt_with_pickup_qr(db, shop):
    order = _paid_order(db, shop, noodles=2, juice=1)
    receipt = _receipt(db, order.order_id)

    with api_as(db, shop.student_user) as client:
        res = client.get(f"{API}/orders/{order.order_id}/receipt")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["receipt_number"] == receipt.receipt_number
    assert body["qr_payload"] == f"SCP-RECEIPT:{receipt.qr_code_token}"
    assert body["order_status"] == "confirmed"
    assert body["pantry_name"] == "Hostel Pantry"
    assert body["student_name"] == "Priya Student"
    assert body["payment_method"] == "upi"
    assert Decimal(body["total_amount"]) == Decimal("60.00")
    assert {(line["product_name"], line["quantity"]) for line in body["items"]} == {
        (shop.noodles.name, 2), (shop.juice.name, 1),
    }


def test_other_students_cannot_see_a_receipt(db, shop):
    order = _paid_order(db, shop)
    with api_as(db, shop.other_user) as client:
        res = client.get(f"{API}/orders/{order.order_id}/receipt")
    assert res.status_code == 404


def test_staff_see_the_receipt_without_the_qr(db, shop):
    order = _paid_order(db, shop)
    with api_as(db, shop.manager) as client:
        res = client.get(f"{API}/orders/{order.order_id}/receipt")
    assert res.status_code == 200, res.text
    assert res.json()["qr_payload"] is None


def test_unpaid_order_has_no_receipt_yet(db, shop):
    order = _place_order(db, shop)
    with api_as(db, shop.student_user) as client:
        res = client.get(f"{API}/orders/{order.order_id}/receipt")
    assert res.status_code == 404
    assert "payment succeeds" in res.json()["detail"]


# ---------- Order queue and mark ready ----------

def test_queue_lists_paid_orders_oldest_first(db, shop):
    first = _paid_order(db, shop, noodles=1, juice=0)
    second = _paid_order(db, shop, noodles=0, juice=1, student=shop.other_student)
    _place_order(db, shop, noodles=1, juice=0)               # unpaid: not in the queue

    with api_as(db, shop.manager) as client:
        res = client.get(f"{API}/admin/orders", params={"pantry_id": shop.pantry.pantry_id})
        assert res.status_code == 200, res.text
        body = res.json()
        assert [o["order_id"] for o in body["items"]] == [first.order_id, second.order_id]
        assert body["total"] == 2
        assert body["items"][0]["status"] == "confirmed"
        assert body["items"][0]["receipt_number"] == _receipt(db, first.order_id).receipt_number
        assert body["items"][1]["student_name"] == "Kabir Student"

        other_pantry = client.get(f"{API}/admin/orders", params={"pantry_id": shop.library.pantry_id})
        assert other_pantry.json()["total"] == 0


def test_mark_ready_moves_order_along_the_queue(db, shop):
    order = _paid_order(db, shop)

    with api_as(db, shop.manager) as client:
        res = client.post(f"{API}/admin/orders/{order.order_id}/ready")
        assert res.status_code == 200, res.text
        assert res.json()["status"] == "ready"
        assert res.json()["ready_at"] is not None

        again = client.post(f"{API}/admin/orders/{order.order_id}/ready")
        assert again.status_code == 200                        # repeating it is harmless

        ready = client.get(f"{API}/admin/orders", params={"pantry_id": shop.pantry.pantry_id, "status": "ready"})
        assert [o["order_id"] for o in ready.json()["items"]] == [order.order_id]


def test_unpaid_order_cannot_be_marked_ready(db, shop):
    order = _place_order(db, shop)
    with api_as(db, shop.manager) as client:
        res = client.post(f"{API}/admin/orders/{order.order_id}/ready")
    assert res.status_code == 409
    assert _fresh(db, Order, order.order_id).status == "pending"

def test_staff_can_cancel_paid_order_and_release_stock(db, shop):
    order = _paid_order(db, shop)
    receipt = _receipt(db, order.order_id)

    with api_as(db, shop.manager) as client:
        res = client.post(
            f"{API}/admin/orders/{order.order_id}/cancel"
        )

    assert res.status_code == 200, res.text
    assert res.json()["status"] == "cancelled"

   

    payment = db.query(Payment).filter(
        Payment.order_id == order.order_id
    ).one()

    refund = db.query(Refund).filter(
        Refund.payment_id == payment.payment_id
    ).one()

    assert payment.status == "refunded"
    assert refund.status == "success"
    assert refund.transaction_id is not None

    # Receipt must no longer be usable for pickup.
    assert _fresh(db, Receipt, receipt.receipt_id).redemption_status == "void"

    # Reserved stock must return to available stock.
    noodles = _fresh(db, Inventory, shop.inv_noodles.inventory_id)
    juice = _fresh(db, Inventory, shop.inv_juice.inventory_id)

    assert noodles.available_quantity == 10
    assert noodles.reserved_quantity == 0
    assert juice.available_quantity == 5
    assert juice.reserved_quantity == 0

# ---------- Pickup ----------
def test_staff_cannot_cancel_collected_order(db, shop):
    with api_as(db, shop.manager) as client:
        order, receipt = _ready_order(db, shop, client)

        pickup = client.post(
            f"{API}/admin/orders/pickup",
            json={"code": receipt.qr_code_token},
        )
        assert pickup.status_code == 200

        cancel = client.post(
            f"{API}/admin/orders/{order.order_id}/cancel"
        )

    assert cancel.status_code == 409
    assert _fresh(db, Order, order.order_id).status == "collected"

def _ready_order(db, shop, client, **kwargs):
    order = _paid_order(db, shop, **kwargs)
    assert client.post(f"{API}/admin/orders/{order.order_id}/ready").status_code == 200
    return order, _receipt(db, order.order_id)


def test_pickup_hands_over_order_and_takes_stock_off_the_shelf(db, shop):
    with api_as(db, shop.manager) as client:
        order, receipt = _ready_order(db, shop, client, noodles=2, juice=1)
        res = client.post(f"{API}/admin/orders/pickup", json={
            "code": receipt_service.qr_payload(receipt), "pantry_id": shop.pantry.pantry_id,
        })
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "collected"
    assert res.json()["collected_by"] == shop.manager.user_id

    receipt = _receipt(db, order.order_id)
    assert receipt.redemption_status == "redeemed"
    assert receipt.redeemed_by == shop.manager.user_id
    assert _fresh(db, Order, order.order_id).collected_at is not None

    noodles = _fresh(db, Inventory, shop.inv_noodles.inventory_id)
    juice = _fresh(db, Inventory, shop.inv_juice.inventory_id)
    assert (noodles.available_quantity, noodles.reserved_quantity) == (8, 0)
    assert (juice.available_quantity, juice.reserved_quantity) == (4, 0)
    # Batches hold what is physically on the shelf.
    shelf = db.scalar(select(func.sum(InventoryBatch.quantity))
                      .where(InventoryBatch.inventory_id == noodles.inventory_id))
    assert shelf == 8

    sales = db.execute(
        select(InventoryTransaction.inventory_id, InventoryTransaction.quantity_change)
        .where(InventoryTransaction.transaction_type == "sale",
               InventoryTransaction.reference == str(order.order_id))
    ).all()
    assert sorted(sales) == sorted([(noodles.inventory_id, -2), (juice.inventory_id, -1)])


def test_pickup_accepts_the_bare_token(db, shop):
    with api_as(db, shop.manager) as client:
        _, receipt = _ready_order(db, shop, client)
        res = client.post(f"{API}/admin/orders/pickup", json={"code": receipt.qr_code_token})
    assert res.status_code == 200, res.text


def test_receipt_cannot_be_collected_twice(db, shop):
    with api_as(db, shop.manager) as client:
        order, receipt = _ready_order(db, shop, client)
        payload = {"code": receipt_service.qr_payload(receipt)}
        assert client.post(f"{API}/admin/orders/pickup", json=payload).status_code == 200
        again = client.post(f"{API}/admin/orders/pickup", json=payload)
    assert again.status_code == 409
    assert "already collected" in again.json()["detail"]
    assert _fresh(db, Inventory, shop.inv_noodles.inventory_id).available_quantity == 8   # taken once only


def test_order_must_be_ready_before_pickup(db, shop):
    order = _paid_order(db, shop)
    receipt = _receipt(db, order.order_id)
    with api_as(db, shop.manager) as client:
        res = client.post(f"{API}/admin/orders/pickup", json={"code": receipt_service.qr_payload(receipt)})
    assert res.status_code == 409
    assert "Mark it ready" in res.json()["detail"]
    assert _receipt(db, order.order_id).redemption_status == "unused"


def test_pickup_rejects_unknown_code(db, shop):
    with api_as(db, shop.manager) as client:
        res = client.post(f"{API}/admin/orders/pickup", json={"code": "SCP-RECEIPT:not-a-real-token-123456"})
    assert res.status_code == 404


def test_pickup_rejects_receipt_from_another_pantry(db, shop):
    with api_as(db, shop.manager) as client:
        order, receipt = _ready_order(db, shop, client)
        res = client.post(f"{API}/admin/orders/pickup", json={
            "code": receipt.qr_code_token, "pantry_id": shop.library.pantry_id,
        })
    assert res.status_code == 409
    assert "Hostel Pantry" in res.json()["detail"]
    assert _fresh(db, Order, order.order_id).status == "ready"


def test_pickup_never_hands_over_expired_units(db, shop):
    with api_as(db, shop.manager) as client:
        # Ordered while all 5 juice units were fresh...
        order, receipt = _ready_order(db, shop, client, noodles=0, juice=3)

        # ...but that batch expired before pickup, and only 2 fresh units have arrived since.
        old_batch = db.scalars(select(InventoryBatch).where(
            InventoryBatch.inventory_id == shop.inv_juice.inventory_id)).one()
        old_batch.expiry_date = datetime.now(timezone.utc) - timedelta(hours=1)
        juice = _fresh(db, Inventory, shop.inv_juice.inventory_id)
        fresh_batch = inv.stock_in(db, juice, quantity=2, expiry_date=date.today() + timedelta(days=10),
                                   user_id=None)
        db.commit()

        res = client.post(f"{API}/admin/orders/pickup", json={"code": receipt.qr_code_token})
    assert res.status_code == 409
    assert "expiry" in res.json()["detail"]

    # Nothing changed: the order is still waiting and the stock is still reserved.
    assert _receipt(db, order.order_id).redemption_status == "unused"
    assert _fresh(db, Order, order.order_id).status == "ready"
    assert _fresh(db, Inventory, shop.inv_juice.inventory_id).reserved_quantity == 3
    assert _fresh(db, InventoryBatch, fresh_batch.batch_id).quantity == 2


def test_pickup_takes_earliest_unexpired_batch_first(db, shop):
    later = inv.stock_in(db, shop.inv_noodles, quantity=4, expiry_date=date.today() + timedelta(days=200),
                         user_id=None)
    db.commit()
    with api_as(db, shop.manager) as client:
        _, receipt = _ready_order(db, shop, client, noodles=3, juice=0)
        assert client.post(f"{API}/admin/orders/pickup", json={"code": receipt.qr_code_token}).status_code == 200

    assert _fresh(db, InventoryBatch, later.batch_id).quantity == 4      # newer batch untouched
    earlier = db.scalars(select(InventoryBatch).where(
        InventoryBatch.inventory_id == shop.inv_noodles.inventory_id,
        InventoryBatch.batch_id != later.batch_id)).one()
    assert earlier.quantity == 7


# ---------- Who may do what ----------

def test_unassigned_attendant_sees_no_orders_and_cannot_act(db, shop):
    order = _paid_order(db, shop)
    receipt = _receipt(db, order.order_id)
    with api_as(db, shop.attendant) as client:
        queue = client.get(f"{API}/admin/orders")
        assert queue.status_code == 200
        assert queue.json()["total"] == 0
        assert client.post(f"{API}/admin/orders/{order.order_id}/ready").status_code == 403
        assert client.post(f"{API}/admin/orders/pickup",
                           json={"code": receipt.qr_code_token}).status_code == 403

def test_unassigned_attendant_cannot_cancel_order(db, shop):
    order = _paid_order(db, shop)

    with api_as(db, shop.attendant) as client:
        res = client.post(
            f"{API}/admin/orders/{order.order_id}/cancel"
        )

    assert res.status_code == 403
    assert _fresh(db, Order, order.order_id).status == "confirmed"

def test_students_cannot_use_the_counter(db, shop):
    order = _paid_order(db, shop)
    receipt = _receipt(db, order.order_id)
    with api_as(db, shop.student_user) as client:
        assert client.get(f"{API}/admin/orders").status_code == 403
        assert client.post(f"{API}/admin/orders/{order.order_id}/ready").status_code == 403
        assert client.post(f"{API}/admin/orders/pickup",
                           json={"code": receipt.qr_code_token}).status_code == 403


# ---------- Students place and pay for orders ----------

from app.core.config import settings  # noqa: E402
from app.models.offer import Offer  # noqa: E402


@pytest.fixture
def demo_payments(monkeypatch):
    monkeypatch.setattr(settings, "DEMO_PAYMENTS_ENABLED", True)


def _order_body(shop, noodles=2, juice=1, **extra):
    items = []
    if noodles:
        items.append({"product_id": shop.noodles.product_id, "quantity": noodles})
    if juice:
        items.append({"product_id": shop.juice.product_id, "quantity": juice})
    return {"pantry_id": shop.pantry.pantry_id, "items": items, **extra}


def test_student_places_order_and_stock_is_reserved(db, shop):
    with api_as(db, shop.student_user) as client:
        res = client.post(f"{API}/orders", json=_order_body(shop))
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["status"] == "pending"
    assert body["payment_status"] == "unpaid"
    assert body["receipt_number"] is None
    assert Decimal(body["total_amount"]) == Decimal("60.00")
    assert body["reservation_expires_at"] is not None
    noodles = _fresh(db, Inventory, shop.inv_noodles.inventory_id)
    assert (noodles.available_quantity, noodles.reserved_quantity) == (8, 2)


def test_retrying_with_the_same_key_returns_the_same_order(db, shop):
    with api_as(db, shop.student_user) as client:
        headers = {"Idempotency-Key": f"checkout-{uuid4().hex}"}
        first = client.post(f"{API}/orders", json=_order_body(shop), headers=headers)
        second = client.post(f"{API}/orders", json=_order_body(shop), headers=headers)
    assert first.status_code == second.status_code == 201
    assert first.json()["order_id"] == second.json()["order_id"]
    assert _fresh(db, Inventory, shop.inv_noodles.inventory_id).reserved_quantity == 2   # reserved once


def test_promo_code_is_applied_by_the_server(db, shop):
    now = datetime.now(timezone.utc)
    db.add(Offer(name="Ten off", code=f"TEN{shop.uid}", discount_type="fixed", discount_value=Decimal("10"),
                 min_order_amount=Decimal("50"), start_at=now - timedelta(hours=1),
                 end_at=now + timedelta(days=1), is_active=True, student_exclusive=True))
    db.commit()
    with api_as(db, shop.student_user) as client:
        ok = client.post(f"{API}/orders", json=_order_body(shop, promo_code=f"ten{shop.uid}"))
        too_small = client.post(f"{API}/orders", json=_order_body(shop, noodles=1, juice=0,
                                                                  promo_code=f"TEN{shop.uid}"))
        unknown = client.post(f"{API}/orders", json=_order_body(shop, promo_code="NOPE"))
    assert ok.status_code == 201, ok.text
    assert Decimal(ok.json()["discount_amount"]) == Decimal("10.00")
    assert Decimal(ok.json()["total_amount"]) == Decimal("50.00")
    assert too_small.status_code == 400 and "more to use this code" in too_small.json()["detail"]
    assert unknown.status_code == 400


def test_expired_units_cannot_be_ordered(db, shop):
    # Only 2 fresh units of juice; 5 expired ones are still on the shelf.
    db.add(InventoryBatch(inventory_id=shop.inv_juice.inventory_id, quantity=5,
                          expiry_date=datetime.now(timezone.utc) - timedelta(days=1)))
    shop.inv_juice.available_quantity += 5
    db.commit()
    with api_as(db, shop.student_user) as client:
        res = client.post(f"{API}/orders", json=_order_body(shop, noodles=0, juice=6))
    assert res.status_code == 400
    assert "Available: 5" in res.json()["detail"]


def test_orders_only_at_open_pantries_on_own_campus(db, shop):
    other_uni = University(name=f"Elsewhere {shop.uid}")
    db.add(other_uni)
    db.flush()
    elsewhere = Pantry(university_id=other_uni.university_id, code=f"EL-{shop.uid}", name="Elsewhere",
                       qr_token=f"el-{shop.uid}", is_active=True)
    db.add(elsewhere)
    shop.library.is_active = False
    db.commit()
    with api_as(db, shop.student_user) as client:
        foreign = client.post(f"{API}/orders", json={**_order_body(shop), "pantry_id": elsewhere.pantry_id})
        closed = client.post(f"{API}/orders", json={**_order_body(shop), "pantry_id": shop.library.pantry_id})
    assert foreign.status_code == 404
    assert closed.status_code == 409


def test_unverified_students_cannot_order(db, shop):
    shop.student.verification_status = "pending"
    db.commit()
    with api_as(db, shop.student_user) as client:
        res = client.post(f"{API}/orders", json=_order_body(shop))
    assert res.status_code == 403


def test_demo_payment_confirms_order_and_issues_receipt(db, shop, demo_payments):
    with api_as(db, shop.student_user) as client:
        order_id = client.post(f"{API}/orders", json=_order_body(shop)).json()["order_id"]
        res = client.post(f"{API}/orders/{order_id}/pay", json={"payment_method": "upi"})
        assert res.status_code == 200, res.text
        assert res.json()["payment"]["status"] == "success"
        order = res.json()["order"]
        assert order["status"] == "confirmed"
        assert order["payment_status"] == "paid"
        assert order["receipt_number"].startswith("RCPT-")

        again = client.post(f"{API}/orders/{order_id}/pay", json={"payment_method": "upi"})
        assert again.status_code == 400                           # never charged twice

        receipt = client.get(f"{API}/orders/{order_id}/receipt")
        assert receipt.json()["qr_payload"].startswith("SCP-RECEIPT:")

def test_complete_order_lifecycle(db, shop, demo_payments):
    # 1. Student places an order.
    with api_as(db, shop.student_user) as client:
        placed = client.post(
            f"{API}/orders",
            json=_order_body(shop),
        )
        assert placed.status_code == 201, placed.text

        order_id = placed.json()["order_id"]
        assert placed.json()["status"] == "pending"

        # 2. Student completes payment.
        payment = client.post(
            f"{API}/orders/{order_id}/pay",
            json={"payment_method": "upi"},
        )
        assert payment.status_code == 200, payment.text
        assert payment.json()["order"]["status"] == "confirmed"

    # 3. Verify receipt generation.
    receipt = _receipt(db, order_id)
    assert receipt is not None
    assert receipt.redemption_status == "unused"

    # 4. Staff marks the order ready and collects it.
    with api_as(db, shop.manager) as client:
        ready = client.post(f"{API}/admin/orders/{order_id}/ready")
        assert ready.status_code == 200, ready.text
        assert ready.json()["status"] == "ready"

        pickup = client.post(
            f"{API}/admin/orders/pickup",
            json={"code": receipt.qr_code_token},
        )
        assert pickup.status_code == 200, pickup.text
        assert pickup.json()["status"] == "collected"

    # 5. Verify final order and inventory state.
    assert _fresh(db, Order, order_id).status == "collected"
    assert _fresh(db, Receipt, receipt.receipt_id).redemption_status == "redeemed"

    noodles = _fresh(db, Inventory, shop.inv_noodles.inventory_id)
    juice = _fresh(db, Inventory, shop.inv_juice.inventory_id)

    assert noodles.available_quantity == 8
    assert noodles.reserved_quantity == 0
    assert juice.available_quantity == 4
    assert juice.reserved_quantity == 0

def test_failed_demo_payment_leaves_order_pending(db, shop, demo_payments):
    with api_as(db, shop.student_user) as client:
        order_id = client.post(f"{API}/orders", json=_order_body(shop)).json()["order_id"]
        res = client.post(f"{API}/orders/{order_id}/pay",
                          json={"payment_method": "card", "simulate_success": False})
    assert res.status_code == 200, res.text
    assert res.json()["payment"]["status"] == "failed"
    assert res.json()["order"]["status"] == "pending"
    assert res.json()["order"]["payment_status"] == "failed"
    assert _receipt(db, order_id) is None


def test_demo_payment_is_off_unless_enabled(db, shop, monkeypatch):
    monkeypatch.setattr(settings, "DEMO_PAYMENTS_ENABLED", False)
    with api_as(db, shop.student_user) as client:
        order_id = client.post(f"{API}/orders", json=_order_body(shop)).json()["order_id"]
        res = client.post(f"{API}/orders/{order_id}/pay", json={"payment_method": "upi"})
    assert res.status_code == 403
    assert _fresh(db, Order, order_id).status == "pending"


def test_students_see_only_their_own_orders(db, shop, demo_payments):
    mine = _paid_order(db, shop, noodles=1, juice=0)
    newer = _place_order(db, shop, noodles=0, juice=1)
    theirs = _paid_order(db, shop, noodles=1, juice=0, student=shop.other_student)
    with api_as(db, shop.student_user) as client:
        listing = client.get(f"{API}/orders")
        assert [o["order_id"] for o in listing.json()["items"]] == [newer.order_id, mine.order_id]
        assert client.get(f"{API}/orders/{mine.order_id}").status_code == 200
        assert client.get(f"{API}/orders/{theirs.order_id}").status_code == 404
        assert client.post(f"{API}/orders/{theirs.order_id}/pay",
                           json={"payment_method": "upi"}).status_code == 404


# ---------- Counter lookup ----------

def test_lookup_shows_the_order_without_changing_it(db, shop):
    order = _paid_order(db, shop)
    receipt = _receipt(db, order.order_id)
    with api_as(db, shop.manager) as client:
        res = client.post(f"{API}/admin/orders/lookup", json={"code": receipt_service.qr_payload(receipt)})
        assert res.status_code == 200, res.text
        assert res.json()["order_id"] == order.order_id
        assert res.json()["student_name"] == "Priya Student"
        assert res.json()["status"] == "confirmed"
        assert client.post(f"{API}/admin/orders/lookup", json={"code": "unknown-token-0000000000"}).status_code == 404
        wrong = client.post(f"{API}/admin/orders/lookup",
                            json={"code": receipt.qr_code_token, "pantry_id": shop.library.pantry_id})
        assert wrong.status_code == 409
    assert _receipt(db, order.order_id).redemption_status == "unused"


def test_collected_order_names_who_handed_it_over(db, shop):
    with api_as(db, shop.manager) as client:
        _, receipt = _ready_order(db, shop, client)
        res = client.post(f"{API}/admin/orders/pickup", json={"code": receipt.qr_code_token})
    assert res.json()["collected_by_name"] == "Manoj Manager"


# ---------- Voiding receipts (for the order cancel / refund flow) ----------

def test_voided_receipt_cannot_be_collected_and_hides_the_qr(db, shop):
    with api_as(db, shop.manager) as client:
        order, receipt = _ready_order(db, shop, client)
    voided = receipt_service.void_receipt(db, order.order_id)
    db.commit()
    assert voided.redemption_status == "void"

    with api_as(db, shop.manager) as client:
        res = client.post(f"{API}/admin/orders/pickup", json={"code": receipt_service.qr_payload(receipt)})
        assert res.status_code == 409
        assert "cancelled" in res.json()["detail"]
    with api_as(db, shop.student_user) as client:
        assert client.get(f"{API}/orders/{order.order_id}/receipt").json()["qr_payload"] is None
    assert _fresh(db, Order, order.order_id).status == "ready"   # the order itself is the caller's to change


def test_voiding_twice_changes_nothing_and_unpaid_orders_have_no_receipt(db, shop):
    order = _paid_order(db, shop)
    first = receipt_service.void_receipt(db, order.order_id)
    again = receipt_service.void_receipt(db, order.order_id)
    assert first.receipt_id == again.receipt_id and again.redemption_status == "void"
    assert receipt_service.void_receipt(db, _place_order(db, shop, noodles=1, juice=0).order_id) is None


def test_collected_receipt_cannot_be_voided(db, shop):
    with api_as(db, shop.manager) as client:
        order, receipt = _ready_order(db, shop, client)
        assert client.post(f"{API}/admin/orders/pickup",
                           json={"code": receipt_service.qr_payload(receipt)}).status_code == 200
    with pytest.raises(receipt_service.ReceiptAlreadyCollected):
        receipt_service.void_receipt(db, order.order_id)
    assert _receipt(db, order.order_id).redemption_status == "redeemed"
