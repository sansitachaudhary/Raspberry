import os
import importlib.util
import sys
import types

os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_NAME", "campus_pantry_test")
os.environ.setdefault("DB_USER", "test")
os.environ.setdefault("DB_PASSWORD", "test")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-for-isolated-tests-32-bytes")
if importlib.util.find_spec("bcrypt") is None:
    # Password hashing is not exercised here; auth tests only encode/decode JWTs.
    sys.modules["bcrypt"] = types.ModuleType("bcrypt")

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import shutil
from datetime import date
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

import app.models
from app.database.base import Base
from app.models.notification import Notification
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.pantry import Pantry
from app.models.payment import Payment
from app.models.product import Product
from app.models.student import Student
from app.models.university import University
from app.models.user import User
from app.models.inventory import Inventory
from app.models.inventory_batch import InventoryBatch
from app.models.inventory_transaction import InventoryTransaction
from app.models.offer import Offer
from app.models.verification_attempt import VerificationAttempt
from app.models.admin_university_assignment import AdminUniversityAssignment
from app.models.email_otp import EmailOTP
from app.core.security import create_access_token
from app.database.connection import get_db
from app.routers.analytics import router as analytics_router
from app.routers.notifications import router as notifications_router
from app.services.analytics_service import daily_sales, sales_by_pantry, top_products
from app.services.notification_service import mark_read, notify


@pytest.fixture
def db():
    scratch = Path(__file__).parent / f".analytics-test-{uuid4().hex}"
    scratch.mkdir()
    engine = create_engine(f"sqlite:///{scratch / 'analytics.sqlite'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    Base.metadata.drop_all(engine)
    engine.dispose()
    shutil.rmtree(scratch)


@pytest.fixture
def api():
    scratch = Path(__file__).parent / f".analytics-api-test-{uuid4().hex}"
    scratch.mkdir()
    engine = create_engine(
        f"sqlite:///{scratch / 'api.sqlite'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    app = FastAPI()
    app.include_router(notifications_router, prefix="/api/v1")
    app.include_router(analytics_router, prefix="/api/v1")

    def override_db():
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client, factory
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()
    shutil.rmtree(scratch)


def _sales_fixture(db):
    suffix = uuid4().hex
    university = University(name=f"U-{suffix}")
    user = User(name="Student", email=f"s-{suffix}@example.test", password_hash="x", role="student")
    admin = User(name="Admin", email=f"a-{suffix}@example.test", password_hash="x", role="admin")
    db.add_all([university, user, admin]); db.flush()
    student = Student(user_id=user.user_id, university_id=university.university_id,
                      enrollment_number=suffix, verification_status="verified")
    pantry = Pantry(university_id=university.university_id, name="Pantry", qr_token=suffix)
    product = Product(name="Notebook", category="Stationery")
    db.add_all([student, pantry, product]); db.flush()
    order = Order(student_id=student.student_id, pantry_id=pantry.pantry_id,
                  subtotal=Decimal("20"), discount_amount=Decimal("0"), tax_amount=Decimal("0"),
                  total_amount=Decimal("20"), status="collected", created_at=datetime.now(timezone.utc))
    db.add(order); db.flush()
    db.add_all([
        OrderItem(order_id=order.order_id, product_id=product.product_id, quantity=2,
                  unit_price=Decimal("10"), subtotal=Decimal("20")),
        Payment(order_id=order.order_id, amount=Decimal("20"), payment_method="test", status="success"),
    ])
    db.flush()
    return user, admin, order, pantry, product


def test_notify_deduplicates_related_event_and_mark_read(db):
    user, _, *_ = _sales_fixture(db)
    first = notify(db, user.user_id, "order_ready", "Ready", "Ready", "order", 42)
    second = notify(db, user.user_id, "order_ready", "Ready", "Ready", "order", 42)
    db.commit()
    assert first.notification_id == second.notification_id
    assert mark_read(db, first).is_read is True
    assert first.read_at is not None
    assert db.scalars(select(Notification).where(Notification.user_id == user.user_id)).all() == [first]


def test_notify_rejects_missing_recipient(db):
    with pytest.raises(ValueError, match="recipient"):
        notify(db, 99999, "system", "Title", "Message")


def test_notification_respects_caller_transaction_rollback(db):
    user, *_ = _sales_fixture(db)
    notify(db, user.user_id, "order_ready", "Ready", "Ready", "order", 81)
    db.rollback()
    assert db.scalars(select(Notification).where(
        Notification.user_id == user.user_id, Notification.related_entity_id == 81
    )).all() == []


def test_reservation_expiry_notification_is_committed_with_expiry_and_stock_release(db):
    from app.services.reservation_service import expire_reservations

    _, _, order, pantry, product = _sales_fixture(db)
    order.status = "pending"
    order.reservation_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    inventory = Inventory(pantry_id=pantry.pantry_id, product_id=product.product_id,
        selling_price=Decimal("10"), available_quantity=0, reserved_quantity=2, reorder_level=1)
    db.add(inventory); db.flush()

    assert expire_reservations(db) == 1
    db.refresh(order)
    db.refresh(inventory)
    notice = db.scalar(select(Notification).where(
        Notification.notification_type == "order_expired",
        Notification.related_entity_id == order.order_id,
    ))
    assert order.status == "expired"
    assert inventory.available_quantity == 2 and inventory.reserved_quantity == 0
    assert notice is not None and "Check your payment status" in notice.message


def test_order_ready_notification_is_created_on_ready_transition(db):
    pytest.importorskip("qrcode")
    from app.services.pickup_service import mark_ready

    _, admin, order, _, _ = _sales_fixture(db)
    order.status = "confirmed"
    db.flush()

    result = mark_ready(db, admin, order.order_id)
    notice = db.scalar(select(Notification).where(
        Notification.notification_type == "order_ready",
        Notification.related_entity_id == order.order_id,
    ))
    assert result.status == "ready"
    assert notice is not None and "ready for collection" in notice.message


def test_institutional_email_success_notification_is_transactional(db, monkeypatch):
    pytest.importorskip("rapidfuzz")
    pytest.importorskip("pytesseract")
    from app.services import email_verification

    university = University(name=f"OTP U-{uuid4().hex}", email_domain="example.test")
    user = User(name="OTP Student", email=f"otp-{uuid4().hex}@example.test",
        password_hash="x", role="student")
    db.add_all([university, user]); db.flush()
    student = Student(user_id=user.user_id, university_id=university.university_id,
        enrollment_number=f"OTP-{uuid4().hex}", verification_status="pending")
    db.add(student); db.flush()
    otp = "246810"
    db.add(EmailOTP(user_id=user.user_id, email=user.email,
        otp_hash=email_verification._hash_otp(user.user_id, otp),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5), attempts=0))
    db.flush()
    monkeypatch.setattr(email_verification, "verification_expiry",
        lambda _db, _student: datetime.now(timezone.utc) + timedelta(days=30))

    email_verification.confirm_email_otp(db, user, student, otp)
    notice = db.scalar(select(Notification).where(
        Notification.notification_type == "email_verification_approved",
        Notification.related_entity_id == student.student_id,
    ))
    assert student.institutional_email_verified is True
    assert notice is not None and "institutional email has been verified" in notice.message


def test_legacy_id_card_review_notifications_follow_access_decisions(db, monkeypatch):
    pytest.importorskip("rapidfuzz")
    pytest.importorskip("pytesseract")
    from types import SimpleNamespace
    from app.routers import admin as admin_router

    _, admin, _, pantry, _ = _sales_fixture(db)
    approved_student_user = User(name="Approved ID", email=f"approved-{uuid4().hex}@example.test",
        password_hash="x", role="student")
    rejected_student_user = User(name="Rejected ID", email=f"rejected-{uuid4().hex}@example.test",
        password_hash="x", role="student")
    db.add_all([approved_student_user, rejected_student_user]); db.flush()
    approved_student = Student(user_id=approved_student_user.user_id, university_id=pantry.university_id,
        enrollment_number=f"APP-{uuid4().hex}", verification_status="under_review")
    rejected_student = Student(user_id=rejected_student_user.user_id, university_id=pantry.university_id,
        enrollment_number=f"REJ-{uuid4().hex}", verification_status="under_review")
    db.add_all([approved_student, rejected_student]); db.flush()
    approved_attempt = VerificationAttempt(student_id=approved_student.student_id,
        method="id_card", status="under_review")
    rejected_attempt = VerificationAttempt(student_id=rejected_student.student_id,
        method="id_card", status="under_review")
    db.add_all([approved_attempt, rejected_attempt]); db.commit()
    monkeypatch.setattr(admin_router, "verification_expiry",
        lambda _db, _student: datetime.now(timezone.utc) + timedelta(days=30))
    request = SimpleNamespace(client=None)

    admin_router.approve_verification(approved_attempt.attempt_id, request, admin, db)
    admin_router.reject_verification(
        rejected_attempt.attempt_id,
        admin_router.VerificationRejectRequest(reason="Please upload a clearer student card."),
        request,
        admin,
        db,
    )
    approved_notice = db.scalar(select(Notification).where(
        Notification.related_entity_id == approved_attempt.attempt_id,
        Notification.notification_type == "id_card_verification_approved",
    ))
    rejected_notice = db.scalar(select(Notification).where(
        Notification.related_entity_id == rejected_attempt.attempt_id,
        Notification.notification_type == "id_card_verification_rejected",
    ))
    assert approved_student.verification_status == "verified"
    assert rejected_student.verification_status == "rejected"
    assert approved_notice is not None and "ID-card verification has been approved" in approved_notice.message
    assert rejected_notice is not None and "clearer student card" in rejected_notice.message


def test_paid_sales_and_products_aggregate_from_records(db):
    _, _, _, pantry, product = _sales_fixture(db)
    university_ids = [pantry.university_id]
    pantry_rows = sales_by_pantry(db, university_ids)
    days = daily_sales(db, university_ids)
    products = top_products(db, university_ids)
    assert pantry_rows[0]["total_paid_sales"] == Decimal("20.00")
    assert pantry_rows[0]["paid_orders"] == 1
    assert days[0]["paid_orders"] == 1
    assert products[0]["product_id"] == product.product_id
    assert products[0]["total_quantity_sold"] == 2
    assert products[0]["gross_item_sales"] == Decimal("20.00")
    assert pantry_rows[0]["pantry_id"] == pantry.pantry_id


def test_unpaid_orders_are_not_revenue(db):
    _, _, order, pantry, _ = _sales_fixture(db)
    db.query(Payment).filter(Payment.order_id == order.order_id).delete()
    db.flush()
    university_ids = [pantry.university_id]
    assert sales_by_pantry(db, university_ids) == []
    assert daily_sales(db, university_ids) == []
    assert top_products(db, university_ids) == []


def _auth(user):
    token = create_access_token(user.user_id, user.role)[0]
    return {"Authorization": f"Bearer {token}"}


def test_notification_ownership_pagination_and_read_all_api(api):
    client, factory = api
    with factory() as db:
        owner = User(name="Owner", email="owner@example.test", password_hash="x", role="student")
        other = User(name="Other", email="other@example.test", password_hash="x", role="student")
        db.add_all([owner, other]); db.flush()
        owned = [notify(db, owner.user_id, "notice", f"Title {n}", "Message", "order", n) for n in (1, 2, 3)]
        foreign = notify(db, other.user_id, "notice", "Private", "Other", "order", 9)
        db.commit()
        owner_id, other_notification_id = owner.user_id, foreign.notification_id
        owned_ids = [item.notification_id for item in owned]

    owner = User(user_id=owner_id, name="Owner", email="owner@example.test", password_hash="x", role="student")
    headers = _auth(owner)
    first_page = client.get("/api/v1/notifications?page=1&page_size=2&unread_only=true", headers=headers)
    assert first_page.status_code == 200
    assert first_page.json()["total"] == 3
    assert len(first_page.json()["items"]) == 2
    assert all(item["user_id"] == owner_id for item in first_page.json()["items"])
    assert client.patch(f"/api/v1/notifications/{other_notification_id}/read", headers=headers).status_code == 404
    assert client.patch(f"/api/v1/notifications/{owned_ids[0]}/read", headers=headers).status_code == 200
    remaining = client.patch("/api/v1/notifications/read-all", headers=headers)
    assert remaining.status_code == 200 and remaining.json()["updated"] == 2
    assert client.get("/api/v1/notifications?unread_only=true", headers=headers).json()["total"] == 0


def test_analytics_admin_authorization_and_empty_datasets(api):
    client, factory = api
    paths = client.app.openapi()["paths"]
    assert "/api/v1/notifications" in paths
    assert "/api/v1/admin/analytics/inventory/waste" in paths
    with factory() as db:
        student = User(name="Student", email="student@example.test", password_hash="x", role="student")
        admin = User(name="Admin", email="admin@example.test", password_hash="x", role="admin")
        university = University(name="Admin University")
        db.add_all([student, admin, university]); db.flush()
        db.add(AdminUniversityAssignment(admin_user_id=admin.user_id, university_id=university.university_id))
        db.commit()
        student_id, admin_id = student.user_id, admin.user_id
    student = User(user_id=student_id, name="Student", email="student@example.test", password_hash="x", role="student")
    admin = User(user_id=admin_id, name="Admin", email="admin@example.test", password_hash="x", role="admin")
    denied = client.get("/api/v1/admin/analytics/verifications", headers=_auth(student))
    assert denied.status_code == 403
    headers = _auth(admin)
    assert client.get("/api/v1/admin/analytics/sales/by-pantry", headers=headers).json() == []
    assert client.get("/api/v1/admin/analytics/sales/daily", headers=headers).json() == []
    assert client.get("/api/v1/admin/analytics/products/top", headers=headers).json() == []
    assert client.get("/api/v1/admin/analytics/inventory/near-expiry", headers=headers).json()["total"] == 0
    waste = client.get("/api/v1/admin/analytics/inventory/waste", headers=headers).json()
    assert waste["expired_batches"] == [] and waste["wastage_transactions"] == []
    assert client.get("/api/v1/admin/analytics/offers/usage", headers=headers).json()["total"] == 0
    assert client.get("/api/v1/admin/analytics/verifications", headers=headers).json() == {
        "total_registered_students": 0, "email_verified_students": 0, "unverified_students": 0,
        "pending_supplementary_reviews": 0, "approved_supplementary_documents": 0,
        "rejected_supplementary_documents": 0,
    }


def test_unassigned_admin_is_denied_analytics_by_default(api):
    client, factory = api
    with factory() as db:
        admin = User(name="Unassigned", email="unassigned@example.test", password_hash="x", role="admin")
        db.add(admin); db.commit()
        user = User(user_id=admin.user_id, name=admin.name, email=admin.email,
            password_hash="x", role="admin")
    response = client.get("/api/v1/admin/analytics/sales/by-pantry", headers=_auth(user))
    assert response.status_code == 403


def test_assigned_admin_cannot_read_other_university_analytics(api):
    client, factory = api
    with factory() as db:
        uid = uuid4().hex
        uni_a = University(name=f"University A {uid}")
        uni_b = University(name=f"University B {uid}")
        admin = User(name="Scoped Admin", email=f"admin-{uid}@example.test", password_hash="x", role="admin")
        user_a = User(name="A Student", email=f"a-{uid}@example.test", password_hash="x", role="student")
        user_b = User(name="B Student", email=f"b-{uid}@example.test", password_hash="x", role="student")
        db.add_all([uni_a, uni_b, admin, user_a, user_b]); db.flush()
        student_a = Student(user_id=user_a.user_id, university_id=uni_a.university_id,
            enrollment_number=f"A-{uid}", verification_status="verified", institutional_email_verified=True)
        student_b = Student(user_id=user_b.user_id, university_id=uni_b.university_id,
            enrollment_number=f"B-{uid}", verification_status="verified", institutional_email_verified=True)
        pantry_a = Pantry(university_id=uni_a.university_id, name="Pantry A", qr_token=f"a-{uid}")
        pantry_b = Pantry(university_id=uni_b.university_id, name="Pantry B", qr_token=f"b-{uid}")
        product_a = Product(name="Product A", category="Test")
        product_b = Product(name="Product B", category="Test")
        db.add_all([student_a, student_b, pantry_a, pantry_b, product_a, product_b]); db.flush()
        db.add(AdminUniversityAssignment(admin_user_id=admin.user_id, university_id=uni_a.university_id))
        order_a = Order(student_id=student_a.student_id, pantry_id=pantry_a.pantry_id,
            subtotal=Decimal("20"), discount_amount=Decimal("0"), tax_amount=Decimal("0"),
            total_amount=Decimal("20"), status="collected")
        order_b = Order(student_id=student_b.student_id, pantry_id=pantry_b.pantry_id,
            subtotal=Decimal("90"), discount_amount=Decimal("0"), tax_amount=Decimal("0"),
            total_amount=Decimal("90"), status="collected")
        db.add_all([order_a, order_b]); db.flush()
        db.add_all([
            Payment(order_id=order_a.order_id, amount=Decimal("20"), payment_method="test", status="success"),
            Payment(order_id=order_b.order_id, amount=Decimal("90"), payment_method="test", status="success"),
            OrderItem(order_id=order_a.order_id, product_id=product_a.product_id, quantity=2,
                unit_price=Decimal("10"), subtotal=Decimal("20")),
            OrderItem(order_id=order_b.order_id, product_id=product_b.product_id, quantity=3,
                unit_price=Decimal("30"), subtotal=Decimal("90")),
        ])
        inventory_a = Inventory(pantry_id=pantry_a.pantry_id, product_id=product_a.product_id,
            selling_price=Decimal("10"), available_quantity=5, reserved_quantity=0, reorder_level=1)
        inventory_b = Inventory(pantry_id=pantry_b.pantry_id, product_id=product_b.product_id,
            selling_price=Decimal("30"), available_quantity=5, reserved_quantity=0, reorder_level=1)
        db.add_all([inventory_a, inventory_b]); db.flush()
        now = datetime.now(timezone.utc)
        db.add_all([
            InventoryBatch(inventory_id=inventory_a.inventory_id, quantity=4, expiry_date=now + timedelta(days=2)),
            InventoryBatch(inventory_id=inventory_b.inventory_id, quantity=8, expiry_date=now + timedelta(days=2)),
            InventoryBatch(inventory_id=inventory_a.inventory_id, quantity=1, expiry_date=now - timedelta(days=1)),
            InventoryBatch(inventory_id=inventory_b.inventory_id, quantity=2, expiry_date=now - timedelta(days=1)),
            InventoryTransaction(inventory_id=inventory_a.inventory_id, transaction_type="damage", quantity_change=-1),
            InventoryTransaction(inventory_id=inventory_b.inventory_id, transaction_type="damage", quantity_change=-2),
            Offer(name="Offer A", discount_type="fixed", discount_value=Decimal("2"),
                start_at=now - timedelta(days=1), end_at=now + timedelta(days=1), university_id=uni_a.university_id),
            Offer(name="Offer B", discount_type="fixed", discount_value=Decimal("2"),
                start_at=now - timedelta(days=1), end_at=now + timedelta(days=1), university_id=uni_b.university_id),
            VerificationAttempt(student_id=student_a.student_id, method="id_card", status="under_review"),
            VerificationAttempt(student_id=student_b.student_id, method="id_card", status="rejected"),
        ])
        db.commit()
        token_user = User(user_id=admin.user_id, name=admin.name, email=admin.email,
            password_hash="x", role="admin")
        pantry_b_id = pantry_b.pantry_id
        uni_b_id = uni_b.university_id
        product_a_id = product_a.product_id

    headers = _auth(token_user)
    sales = client.get("/api/v1/admin/analytics/sales/by-pantry?university_id=" + str(uni_b_id), headers=headers)
    assert sales.status_code == 200
    assert [row["pantry_name"] for row in sales.json()] == ["Pantry A"]
    daily = client.get("/api/v1/admin/analytics/sales/daily?university_id=" + str(uni_b_id), headers=headers)
    assert daily.json()[0]["total_paid_sales"] == "20.00"
    top = client.get("/api/v1/admin/analytics/products/top", headers=headers)
    assert [row["product_id"] for row in top.json()] == [product_a_id]
    tampered_top = client.get(f"/api/v1/admin/analytics/products/top?pantry_id={pantry_b_id}", headers=headers)
    assert tampered_top.status_code == 200 and tampered_top.json() == []
    near = client.get("/api/v1/admin/analytics/inventory/near-expiry", headers=headers).json()
    assert near["total"] == 1 and near["items"][0]["pantry_name"] == "Pantry A"
    waste = client.get("/api/v1/admin/analytics/inventory/waste", headers=headers).json()
    assert waste["wastage_transaction_total"] == 1
    assert waste["wastage_transactions"][0]["pantry_name"] == "Pantry A"
    assert waste["expired_batch_total"] == 1
    assert waste["expired_batches"][0]["pantry_name"] == "Pantry A"
    offers = client.get("/api/v1/admin/analytics/offers/usage", headers=headers).json()
    assert [row["offer_name"] for row in offers["items"]] == ["Offer A"]
    stats = client.get("/api/v1/admin/analytics/verifications", headers=headers).json()
    assert stats["total_registered_students"] == 1
    assert stats["pending_supplementary_reviews"] == 1
    assert stats["rejected_supplementary_documents"] == 0


def test_analytics_date_bounds_and_cancelled_or_refunded_orders_excluded(db):
    from zoneinfo import ZoneInfo
    user, _, order, pantry, product = _sales_fixture(db)
    local = ZoneInfo("Asia/Kolkata")
    order.created_at = datetime(2026, 7, 4, 0, 0, tzinfo=local)

    cancelled = Order(student_id=order.student_id, pantry_id=pantry.pantry_id,
        subtotal=Decimal("10"), discount_amount=Decimal("0"), tax_amount=Decimal("0"),
        total_amount=Decimal("10"), status="cancelled", created_at=datetime(2026, 7, 4, 12, tzinfo=local))
    refunded = Order(student_id=order.student_id, pantry_id=pantry.pantry_id,
        subtotal=Decimal("15"), discount_amount=Decimal("0"), tax_amount=Decimal("0"),
        total_amount=Decimal("15"), status="collected", created_at=datetime(2026, 7, 4, 18, tzinfo=local))
    outside = Order(student_id=order.student_id, pantry_id=pantry.pantry_id,
        subtotal=Decimal("7"), discount_amount=Decimal("0"), tax_amount=Decimal("0"),
        total_amount=Decimal("7"), status="collected", created_at=datetime(2026, 7, 5, 0, tzinfo=local))
    db.add_all([cancelled, refunded, outside]); db.flush()
    db.add_all([
        OrderItem(order_id=cancelled.order_id, product_id=product.product_id, quantity=1,
            unit_price=Decimal("10"), subtotal=Decimal("10")),
        OrderItem(order_id=refunded.order_id, product_id=product.product_id, quantity=1,
            unit_price=Decimal("15"), subtotal=Decimal("15")),
        OrderItem(order_id=outside.order_id, product_id=product.product_id, quantity=1,
            unit_price=Decimal("7"), subtotal=Decimal("7")),
        Payment(order_id=cancelled.order_id, amount=Decimal("10"), payment_method="test", status="success"),
        Payment(order_id=refunded.order_id, amount=Decimal("15"), payment_method="test", status="refunded"),
        Payment(order_id=outside.order_id, amount=Decimal("7"), payment_method="test", status="success"),
    ])
    db.flush()
    university_ids = [pantry.university_id]
    rows = sales_by_pantry(db, university_ids, date(2026, 7, 4), date(2026, 7, 4))
    daily = daily_sales(db, university_ids, date(2026, 7, 4), date(2026, 7, 4))
    top = top_products(db, university_ids, date(2026, 7, 4), date(2026, 7, 4))
    assert rows[0]["total_paid_sales"] == Decimal("20.00")
    assert rows[0]["paid_orders"] == 1
    assert len(daily) == 1 and daily[0]["paid_orders"] == 1
    assert top[0]["gross_item_sales"] == Decimal("20.00")


def test_inventory_reports_distinguish_batch_stock_from_recorded_waste(db):
    from zoneinfo import ZoneInfo
    from app.services.analytics_service import near_expiry, waste_report

    _, _, _, pantry, product = _sales_fixture(db)
    inventory = Inventory(pantry_id=pantry.pantry_id, product_id=product.product_id,
        selling_price=Decimal("10"), available_quantity=4, reserved_quantity=1, reorder_level=1)
    db.add(inventory); db.flush()
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    near = InventoryBatch(inventory_id=inventory.inventory_id, quantity=4,
        expiry_date=now + timedelta(days=2))
    expired = InventoryBatch(inventory_id=inventory.inventory_id, quantity=2,
        expiry_date=now - timedelta(days=1))
    db.add_all([near, expired]); db.flush()

    university_ids = [pantry.university_id]
    near_items, near_total = near_expiry(db, university_ids)
    expired_items, expired_total, wastage, wastage_total = waste_report(db, university_ids)
    assert near_total == 1 and near_items[0]["recorded_batch_quantity"] == 4
    assert expired_total == 1 and expired_items[0]["recorded_batch_quantity"] == 2
    assert wastage == [] and wastage_total == 0

    db.add(InventoryTransaction(inventory_id=inventory.inventory_id, transaction_type="expiry",
        quantity_change=-2, notes="Written off", created_at=now))
    db.flush()
    _, _, wastage, wastage_total = waste_report(db, university_ids)
    assert wastage_total == 1 and wastage[0]["quantity"] == 2


def test_verification_statistics_keep_email_and_document_counts_separate(db):
    from app.services.analytics_service import verification_stats

    _, _, _, pantry, _ = _sales_fixture(db)
    university = db.query(University).first()
    verified_user = User(name="Verified", email=f"verified-{uuid4().hex}@example.test",
        password_hash="x", role="student")
    db.add(verified_user); db.flush()
    verified_student = Student(user_id=verified_user.user_id, university_id=university.university_id,
        enrollment_number=f"VER-{uuid4().hex}", institutional_email_verified=True,
        verification_status="verified")
    db.add(verified_student); db.flush()
    db.add_all([
        VerificationAttempt(student_id=verified_student.student_id, method="id_card", status="under_review"),
        VerificationAttempt(student_id=verified_student.student_id, method="id_card", status="verified"),
        VerificationAttempt(student_id=verified_student.student_id, method="id_card", status="rejected"),
    ])
    db.flush()
    stats = verification_stats(db, [pantry.university_id])
    assert stats["total_registered_students"] == 2
    assert stats["email_verified_students"] == 1
    assert stats["unverified_students"] == 1
    assert stats["pending_supplementary_reviews"] == 1
    assert stats["approved_supplementary_documents"] == 1
    assert stats["rejected_supplementary_documents"] == 1


@pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="set TEST_POSTGRES_URL to an isolated PostgreSQL test database")
def test_postgres_concurrent_event_notification_deduplication():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from sqlalchemy import text

    url = os.environ["TEST_POSTGRES_URL"]
    schema = f"notify_test_{uuid4().hex}"
    admin_engine = create_engine(url)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    isolated = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        Base.metadata.create_all(isolated)
        factory = sessionmaker(bind=isolated, expire_on_commit=False)
        with factory() as db:
            user = User(name="Concurrent", email=f"{uuid4().hex}@example.test",
                password_hash="x", role="student")
            db.add(user); db.commit()
            user_id = user.user_id
        barrier = Barrier(2)

        def add_event():
            with factory() as db:
                barrier.wait(timeout=10)
                row = notify(db, user_id, "order_ready", "Ready", "Ready", "order", 912)
                db.commit()
                return row.notification_id

        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(lambda _: add_event(), range(2)))
        assert ids[0] == ids[1]
        with factory() as db:
            assert db.query(Notification).filter(Notification.user_id == user_id).count() == 1
    finally:
        isolated.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()
