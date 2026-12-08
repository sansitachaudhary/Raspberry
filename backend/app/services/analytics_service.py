from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.inventory import Inventory
from app.models.inventory_batch import InventoryBatch
from app.models.inventory_transaction import InventoryTransaction
from app.models.offer import Offer
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.pantry import Pantry
from app.models.payment import Payment
from app.models.product import Product
from app.models.student import Student
from app.models.verification_attempt import VerificationAttempt


def _bounds(start_date: date | None, end_date: date | None):
    if start_date and end_date and start_date > end_date:
        raise ValueError("start_date must be on or before end_date")
    tz = ZoneInfo(settings.PANTRY_TIMEZONE)
    return (
        datetime.combine(start_date, time.min, tzinfo=tz) if start_date else None,
        datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=tz) if end_date else None,
    )


def _paid_order_filter(university_ids: list[int], start_date=None, end_date=None):
    start, end = _bounds(start_date, end_date)
    paid = exists(select(Payment.payment_id).where(
        Payment.order_id == Order.order_id, Payment.status == "success"
    ))
    refunded = exists(select(Payment.payment_id).where(
        Payment.order_id == Order.order_id, Payment.status == "refunded"
    ))
    in_scope = exists(select(Pantry.pantry_id).where(
        Pantry.pantry_id == Order.pantry_id,
        Pantry.university_id.in_(university_ids),
    ).correlate(Order))
    filters = [paid, ~refunded, Order.status != "cancelled", in_scope]
    if start:
        filters.append(Order.created_at >= start)
    if end:
        filters.append(Order.created_at < end)
    return filters


def sales_by_pantry(db: Session, university_ids: list[int], start_date=None, end_date=None):
    rows = db.execute(select(
        Pantry.pantry_id, Pantry.name,
        func.coalesce(func.sum(Order.total_amount), 0),
        func.count(Order.order_id),
    ).join(Order, Order.pantry_id == Pantry.pantry_id)
      .where(Pantry.university_id.in_(university_ids),
             *_paid_order_filter(university_ids, start_date, end_date))
      .group_by(Pantry.pantry_id, Pantry.name).order_by(Pantry.name)).all()
    return [dict(pantry_id=r[0], pantry_name=r[1], total_paid_sales=Decimal(r[2]),
                 paid_orders=r[3], average_order_value=Decimal(r[2]) / r[3] if r[3] else Decimal("0")) for r in rows]


def daily_sales(db: Session, university_ids: list[int], start_date=None, end_date=None):
    filters = _paid_order_filter(university_ids, start_date, end_date)
    # PostgreSQL groups by the configured local pantry date. SQLite is used by isolated tests.
    if db.bind.dialect.name == "postgresql":
        day = func.date(func.timezone(settings.PANTRY_TIMEZONE, Order.created_at))
    else:
        day = func.date(Order.created_at)
    rows = db.execute(select(day, func.coalesce(func.sum(Order.total_amount), 0), func.count(Order.order_id))
        .where(*filters).group_by(day).order_by(day)).all()
    return [dict(date=r[0], total_paid_sales=Decimal(r[1]), paid_orders=r[2]) for r in rows]


def top_products(db: Session, university_ids: list[int], start_date=None, end_date=None, pantry_id=None, limit=20):
    filters = _paid_order_filter(university_ids, start_date, end_date)
    if pantry_id is not None:
        filters.append(Order.pantry_id == pantry_id)
    rows = db.execute(select(Product.product_id, Product.name,
        func.sum(OrderItem.quantity), func.sum(OrderItem.subtotal))
        .join(OrderItem, OrderItem.product_id == Product.product_id)
        .join(Order, Order.order_id == OrderItem.order_id).where(*filters)
        .group_by(Product.product_id, Product.name)
        .order_by(func.sum(OrderItem.quantity).desc(), Product.product_id).limit(limit)).all()
    return [dict(product_id=r[0], product_name=r[1], total_quantity_sold=int(r[2]),
                 gross_item_sales=Decimal(r[3])) for r in rows]


def near_expiry(db: Session, university_ids: list[int], page=1, page_size=50):
    now = datetime.now(ZoneInfo(settings.PANTRY_TIMEZONE))
    cutoff = now + timedelta(days=settings.NEAR_EXPIRY_DAYS)
    base = select(InventoryBatch.batch_id, Product.product_id, Product.name,
        Pantry.pantry_id, Pantry.name, InventoryBatch.quantity, InventoryBatch.expiry_date)
    base = base.join(Inventory, Inventory.inventory_id == InventoryBatch.inventory_id)
    base = base.join(Product, Product.product_id == Inventory.product_id)
    base = base.join(Pantry, Pantry.pantry_id == Inventory.pantry_id)
    filters = [InventoryBatch.expiry_date.is_not(None), InventoryBatch.expiry_date > now,
               InventoryBatch.expiry_date <= cutoff, InventoryBatch.quantity > 0,
               Pantry.university_id.in_(university_ids)]
    total = db.scalar(select(func.count()).select_from(base.where(*filters).subquery())) or 0
    rows = db.execute(base.where(*filters).order_by(InventoryBatch.expiry_date, InventoryBatch.batch_id)
        .offset((page - 1) * page_size).limit(page_size)).all()
    items = [dict(product_id=r[1], product_name=r[2], pantry_id=r[3], pantry_name=r[4],
        batch_id=r[0], recorded_batch_quantity=r[5], expiry_date=r[6],
        days_remaining=max(0, (r[6].date() - now.date()).days)) for r in rows]
    return items, total


def waste(db: Session, university_ids: list[int], page=1, page_size=50):
    base = select(InventoryTransaction.transaction_id, Product.product_id, Product.name,
        Pantry.pantry_id, Pantry.name, InventoryTransaction.quantity_change,
        InventoryTransaction.transaction_type, InventoryTransaction.created_at,
        InventoryTransaction.notes)
    base = base.join(Inventory, Inventory.inventory_id == InventoryTransaction.inventory_id)
    base = base.join(Product, Product.product_id == Inventory.product_id)
    base = base.join(Pantry, Pantry.pantry_id == Inventory.pantry_id)
    filters = [InventoryTransaction.transaction_type.in_(["damage", "expiry"]),
               Pantry.university_id.in_(university_ids)]
    total = db.scalar(select(func.count()).select_from(base.where(*filters).subquery())) or 0
    rows = db.execute(base.where(*filters).order_by(InventoryTransaction.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size)).all()
    items = [dict(transaction_id=r[0], product_id=r[1], product_name=r[2], pantry_id=r[3],
        pantry_name=r[4], quantity=abs(r[5]), waste_type=r[6], wastage_date=r[7], reason=r[8]) for r in rows]
    return items, total


def waste_report(db: Session, university_ids: list[int], page=1, page_size=50):
    transactions, transaction_total = waste(db, university_ids, page, page_size)
    now = datetime.now(ZoneInfo(settings.PANTRY_TIMEZONE))
    batches = select(InventoryBatch.batch_id, Product.product_id, Product.name,
        Pantry.pantry_id, Pantry.name, InventoryBatch.quantity, InventoryBatch.expiry_date)
    batches = batches.join(Inventory, Inventory.inventory_id == InventoryBatch.inventory_id)
    batches = batches.join(Product, Product.product_id == Inventory.product_id)
    batches = batches.join(Pantry, Pantry.pantry_id == Inventory.pantry_id)
    batch_filters = [InventoryBatch.expiry_date.is_not(None), InventoryBatch.expiry_date <= now,
                     InventoryBatch.quantity > 0, Pantry.university_id.in_(university_ids)]
    batch_total = db.scalar(select(func.count()).select_from(batches.where(*batch_filters).subquery())) or 0
    rows = db.execute(batches.where(*batch_filters).order_by(InventoryBatch.expiry_date, InventoryBatch.batch_id)
        .offset((page - 1) * page_size).limit(page_size)).all()
    expired = [dict(batch_id=r[0], product_id=r[1], product_name=r[2], pantry_id=r[3],
        pantry_name=r[4], recorded_batch_quantity=r[5], expiry_date=r[6]) for r in rows]
    return expired, batch_total, transactions, transaction_total


def offer_usage(db: Session, university_ids: list[int]):
    scoped_pantry_ids = select(Pantry.pantry_id).where(Pantry.university_id.in_(university_ids))
    offers = db.scalars(select(Offer).where(
        or_(
            Offer.university_id.in_(university_ids),
            and_(Offer.university_id.is_(None), Offer.pantry_id.in_(scoped_pantry_ids)),
        ),
        or_(Offer.pantry_id.is_(None), Offer.pantry_id.in_(scoped_pantry_ids)),
    ).order_by(Offer.offer_id)).all()
    # Orders do not store an offer_id or redemption rows, so discount totals cannot be attributed.
    return [dict(offer_id=o.offer_id, offer_name=o.name, uses=None, discount_amount=None) for o in offers]


def verification_stats(db: Session, university_ids: list[int]):
    scope = Student.university_id.in_(university_ids)
    total = db.scalar(select(func.count(Student.student_id)).where(scope)) or 0
    email_verified = db.scalar(select(func.count(Student.student_id)).where(
        scope, Student.institutional_email_verified.is_(True))) or 0
    return dict(total_registered_students=total, email_verified_students=email_verified,
        unverified_students=total - email_verified,
        pending_supplementary_reviews=db.scalar(select(func.count(VerificationAttempt.attempt_id)).join(
            Student, Student.student_id == VerificationAttempt.student_id).where(
            scope,
            VerificationAttempt.method == "id_card", VerificationAttempt.status == "under_review")) or 0,
        approved_supplementary_documents=db.scalar(select(func.count(VerificationAttempt.attempt_id)).join(
            Student, Student.student_id == VerificationAttempt.student_id).where(
            scope,
            VerificationAttempt.method == "id_card", VerificationAttempt.status == "verified")) or 0,
        rejected_supplementary_documents=db.scalar(select(func.count(VerificationAttempt.attempt_id)).join(
            Student, Student.student_id == VerificationAttempt.student_id).where(
            scope,
            VerificationAttempt.method == "id_card", VerificationAttempt.status == "rejected")) or 0)
