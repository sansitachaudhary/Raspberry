from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.connection import SessionLocal, engine
from app.models.inventory import Inventory
from app.models.inventory_transaction import InventoryTransaction
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.pantry import Pantry
from app.models.payment import Payment
from app.models.product import Product
from app.models.receipt import Receipt
from app.models.student import Student
from app.models.university import University
from app.models.user import User
from app.services.order_service import create_order
from app.services.payment_service import process_payment
from app.services.reservation_service import expire_reservations
from app.services.student_order_service import cancel_order

@pytest.fixture
def db():
    """
    Create a test database session.

    All changes made during the test are rolled back
    after the test finishes.
    """

    with engine.connect() as connection:
        transaction = connection.begin()

        session = Session(
            bind=connection,
            join_transaction_mode="create_savepoint",
        )

        try:
            yield session

        finally:
            session.close()
            transaction.rollback()

def test_database_session_is_available(db):
    assert db.is_active
    assert db.get_bind() is not None

@pytest.fixture
def order_test_data(db):
    unique_id = uuid4().hex

    university = University(
        name=f"Test University {unique_id}"
    )

    user = User(
        name="Test Student",
        email=f"student-{unique_id}@example.com",
        password_hash="test-password-hash",
        role="student",
    )

    db.add_all([university, user])
    db.flush()

    student = Student(
        user_id=user.user_id,
        university_id=university.university_id,
        enrollment_number=f"TEST-{unique_id}",
        verification_status="verified",
    )

    pantry = Pantry(
        university_id=university.university_id,
        name="Test Pantry",
        qr_token=f"test-qr-{unique_id}",
        is_active=True,
    )

    product = Product(
        name="Test Notebook",
        category="Stationery",
        is_active=True,
    )

    db.add_all([student, pantry, product])
    db.flush()

    inventory = Inventory(
        pantry_id=pantry.pantry_id,
        product_id=product.product_id,
        selling_price=Decimal("25.00"),
        available_quantity=10,
        reserved_quantity=0,
        reorder_level=2,
    )

    db.add(inventory)
    db.flush()

    # Persist fixture records inside the outer test transaction.
    db.commit()

    return {
        "student": student,
        "pantry": pantry,
        "product": product,
        "inventory": inventory,
    }

def test_order_test_data_creation(order_test_data):
    assert order_test_data["student"].student_id is not None
    assert order_test_data["pantry"].pantry_id is not None
    assert order_test_data["product"].product_id is not None

    assert order_test_data["inventory"].available_quantity == 10
    assert order_test_data["inventory"].reserved_quantity == 0


def test_create_order_success(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],

    )

    assert order.order_id is not None
    assert order.student_id == data["student"].student_id
    assert order.pantry_id == data["pantry"].pantry_id

    assert order.subtotal == Decimal("50.00")
    assert order.total_amount == Decimal("50.00")

    assert len(order.items) == 1
    assert order.items[0].quantity == 2
    assert order.items[0].unit_price == Decimal("25.00")
        # Verify inventory reservation
    assert data["inventory"].available_quantity == 8
    assert data["inventory"].reserved_quantity == 2

    # Verify reservation expiry
    assert order.reservation_expires_at is not None
    transactions = db.execute(
        select(InventoryTransaction).where(
            InventoryTransaction.reference == str(order.order_id)
        )
    ).scalars().all()

    assert len(transactions) == 1
    assert transactions[0].transaction_type == "reservation"
    assert transactions[0].quantity_change == -2


def test_create_order_insufficient_stock(db, order_test_data):
    data = order_test_data

    with pytest.raises(ValueError, match="Insufficient stock"):
        create_order(
            db=db,
            student_id=data["student"].student_id,
            pantry_id=data["pantry"].pantry_id,
            items=[
                type(
                    "OrderItemInput",
                    (),
                    {
                        "product_id": data["product"].product_id,
                        "quantity": 15,
                    },
                )()
            ],
        )

    # Refresh inventory after the transaction rollback.
    db.refresh(data["inventory"])

    # Stock must remain unchanged.
    assert data["inventory"].available_quantity == 10
    assert data["inventory"].reserved_quantity == 0


def test_duplicate_order_request(db, order_test_data):
    data = order_test_data
    key = f"test-{uuid4().hex}"

    items = [
        type(
            "OrderItemInput",
            (),
            {
                "product_id": data["product"].product_id,
                "quantity": 2,
            },
        )()
    ]

    first_order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=items,
        idempotency_key=key,
    )

    second_order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=items,
        idempotency_key=key,
    )

    assert first_order.order_id == second_order.order_id

    db.refresh(data["inventory"])

    assert data["inventory"].available_quantity == 8
    assert data["inventory"].reserved_quantity == 2


def test_create_order_with_inactive_pantry(db, order_test_data):
    data = order_test_data

    data["pantry"].is_active = False
    db.commit()

    with pytest.raises(ValueError, match="pantry is currently unavailable"):
        create_order(
            db=db,
            student_id=data["student"].student_id,
            pantry_id=data["pantry"].pantry_id,
            items=[
                type(
                    "OrderItemInput",
                    (),
                    {
                        "product_id": data["product"].product_id,
                        "quantity": 2,
                    },
                )()
            ],
        )

    db.refresh(data["inventory"])

    assert data["inventory"].available_quantity == 10
    assert data["inventory"].reserved_quantity == 0


def test_create_order_with_inactive_product(db, order_test_data):
    data = order_test_data

    data["product"].is_active = False
    db.commit()

    with pytest.raises(ValueError, match="Product .* is unavailable"):
        create_order(
            db=db,
            student_id=data["student"].student_id,
            pantry_id=data["pantry"].pantry_id,
            items=[
                type(
                    "OrderItemInput",
                    (),
                    {
                        "product_id": data["product"].product_id,
                        "quantity": 2,
                    },
                )()
            ],
        )

    db.refresh(data["inventory"])

    assert data["inventory"].available_quantity == 10
    assert data["inventory"].reserved_quantity == 0


def test_concurrent_duplicate_order_requests():
    unique_id = uuid4().hex
    idempotency_key = f"concurrent-{unique_id}"

    setup_db = SessionLocal()

    try:
        university = University(name=f"Concurrent University {unique_id}")
        setup_db.add(university)

        user = User(
            name="Concurrent Test Student",
            email=f"concurrent-{unique_id}@example.com",
            password_hash="test-password",
            role="student",
        )
        setup_db.add(user)
        setup_db.flush()

        student = Student(
            user_id=user.user_id,
            university_id=university.university_id,
            enrollment_number=f"CONCURRENT-{unique_id}",
            verification_status="verified",
        )

        pantry = Pantry(
            university_id=university.university_id,
            name="Concurrent Test Pantry",
            qr_token=f"concurrent-qr-{unique_id}",
            is_active=True,
        )

        product = Product(
            name="Concurrent Test Product",
            category="Test",
            is_active=True,
        )

        setup_db.add_all([student, pantry, product])
        setup_db.flush()

        inventory = Inventory(
            pantry_id=pantry.pantry_id,
            product_id=product.product_id,
            selling_price=Decimal("25.00"),
            available_quantity=10,
            reserved_quantity=0,
            reorder_level=2,
        )

        setup_db.add(inventory)
        setup_db.commit()

        student_id = student.student_id
        pantry_id = pantry.pantry_id
        product_id = product.product_id
        inventory_id = inventory.inventory_id
        user_id = user.user_id
        university_id = university.university_id

    except Exception:
        setup_db.rollback()
        raise
    finally:
        setup_db.close()

    barrier = Barrier(2)

    def place_order():
        session = SessionLocal()

        try:
            barrier.wait(timeout=10)

            return create_order(
                db=session,
                student_id=student_id,
                pantry_id=pantry_id,
                items=[
                    type(
                        "OrderItemInput",
                        (),
                        {
                            "product_id": product_id,
                            "quantity": 2,
                        },
                    )()
                ],
                idempotency_key=idempotency_key,
            )
        finally:
            session.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            future_one = executor.submit(place_order)
            future_two = executor.submit(place_order)

            order_one = future_one.result(timeout=30)
            order_two = future_two.result(timeout=30)

        assert order_one.order_id == order_two.order_id

        verify_db = SessionLocal()

        try:
            inventory = verify_db.get(Inventory, inventory_id)

            assert inventory.available_quantity == 8
            assert inventory.reserved_quantity == 2

            orders = verify_db.query(Order).filter(
                Order.idempotency_key == idempotency_key
            ).all()

            assert len(orders) == 1

        finally:
            verify_db.close()

    finally:
        # Remove only records created by this test.
        cleanup_db = SessionLocal()

        try:
            cleanup_db.query(InventoryTransaction).filter(
                InventoryTransaction.inventory_id == inventory_id
            ).delete(synchronize_session=False)

            # Delete order items before deleting their parent order.
            order = cleanup_db.query(Order).filter(
                Order.idempotency_key == idempotency_key
            ).first()

            if order:
                cleanup_db.query(OrderItem).filter(
                    OrderItem.order_id == order.order_id
                ).delete(synchronize_session=False)

                cleanup_db.delete(order)

            cleanup_db.flush()

            cleanup_db.query(Inventory).filter(
                Inventory.inventory_id == inventory_id
            ).delete(synchronize_session=False)

            cleanup_db.query(Student).filter(
                Student.student_id == student_id
            ).delete(synchronize_session=False)

            cleanup_db.query(Pantry).filter(
                Pantry.pantry_id == pantry_id
            ).delete(synchronize_session=False)

            cleanup_db.query(Product).filter(
                Product.product_id == product_id
            ).delete(synchronize_session=False)

            cleanup_db.query(User).filter(
                User.user_id == user_id
            ).delete(synchronize_session=False)

            cleanup_db.query(University).filter(
                University.university_id == university_id
            ).delete(synchronize_session=False)

            cleanup_db.commit()

        except Exception:
            cleanup_db.rollback()
            raise
        finally:
            cleanup_db.close()  
                      
def test_concurrent_orders_cannot_oversell_stock():
    unique_id = uuid4().hex
    idempotency_keys = [
        f"stock-race-{unique_id}-1",
        f"stock-race-{unique_id}-2",
    ]

    setup_db = SessionLocal()

    try:
        university = University(name=f"Stock Race University {unique_id}")
        setup_db.add(university)

        user = User(
            name="Stock Race Student",
            email=f"stock-race-{unique_id}@example.com",
            password_hash="test-password",
            role="student",
        )
        setup_db.add(user)
        setup_db.flush()

        student = Student(
            user_id=user.user_id,
            university_id=university.university_id,
            enrollment_number=f"STOCK-RACE-{unique_id}",
            verification_status="verified",
        )

        pantry = Pantry(
            university_id=university.university_id,
            name="Stock Race Pantry",
            qr_token=f"stock-race-{unique_id}",
            is_active=True,
        )

        product = Product(
            name=f"Stock Race Product {unique_id}",
            category="Test",
            is_active=True,
        )

        setup_db.add_all([student, pantry, product])
        setup_db.flush()

        inventory = Inventory(
            pantry_id=pantry.pantry_id,
            product_id=product.product_id,
            selling_price=Decimal("25.00"),
            available_quantity=2,
            reserved_quantity=0,
            reorder_level=0,
        )
        setup_db.add(inventory)
        setup_db.commit()

        student_id = student.student_id
        pantry_id = pantry.pantry_id
        product_id = product.product_id
        inventory_id = inventory.inventory_id
        user_id = user.user_id
        university_id = university.university_id

    except Exception:
        setup_db.rollback()
        raise
    finally:
        setup_db.close()

    barrier = Barrier(2)

    def place_order(idempotency_key):
        session = SessionLocal()

        try:
            barrier.wait(timeout=10)

            try:
                order = create_order(
                    db=session,
                    student_id=student_id,
                    pantry_id=pantry_id,
                    items=[
                        type(
                            "OrderItemInput",
                            (),
                            {
                                "product_id": product_id,
                                "quantity": 2,
                            },
                        )()
                    ],
                    idempotency_key=idempotency_key,
                )
                return ("success", order.order_id)

            except ValueError:
                return ("insufficient_stock", None)

        finally:
            session.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(place_order, key)
                for key in idempotency_keys
            ]
            results = [future.result(timeout=30) for future in futures]

        assert sum(result[0] == "success" for result in results) == 1
        assert sum(result[0] == "insufficient_stock" for result in results) == 1

        verify_db = SessionLocal()
        try:
            inventory = verify_db.get(Inventory, inventory_id)

            assert inventory.available_quantity == 0
            assert inventory.reserved_quantity == 2

            orders = verify_db.query(Order).filter(
                Order.idempotency_key.in_(idempotency_keys)
            ).all()

            assert len(orders) == 1

        finally:
            verify_db.close()

    finally:
        cleanup_db = SessionLocal()
        try:
            orders = cleanup_db.query(Order).filter(
                Order.idempotency_key.in_(idempotency_keys)
            ).all()

            order_ids = [order.order_id for order in orders]

            cleanup_db.query(InventoryTransaction).filter(
                InventoryTransaction.inventory_id == inventory_id
            ).delete(synchronize_session=False)

            if order_ids:
                cleanup_db.query(OrderItem).filter(
                    OrderItem.order_id.in_(order_ids)
                ).delete(synchronize_session=False)

                cleanup_db.query(Order).filter(
                    Order.order_id.in_(order_ids)
                ).delete(synchronize_session=False)

            cleanup_db.query(Inventory).filter(
                Inventory.inventory_id == inventory_id
            ).delete(synchronize_session=False)

            cleanup_db.query(Student).filter(
                Student.student_id == student_id
            ).delete(synchronize_session=False)

            cleanup_db.query(Pantry).filter(
                Pantry.pantry_id == pantry_id
            ).delete(synchronize_session=False)

            cleanup_db.query(Product).filter(
                Product.product_id == product_id
            ).delete(synchronize_session=False)

            cleanup_db.query(User).filter(
                User.user_id == user_id
            ).delete(synchronize_session=False)

            cleanup_db.query(University).filter(
                University.university_id == university_id
            ).delete(synchronize_session=False)

            cleanup_db.commit()

        except Exception:
            cleanup_db.rollback()
            raise
        finally:
            cleanup_db.close()

def test_expired_reservation_restores_stock(db, order_test_data):
    data = order_test_data

    # Create an order that reserves 2 units.
    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    # Confirm stock has been reserved.
    db.refresh(data["inventory"])
    assert data["inventory"].available_quantity == 8
    assert data["inventory"].reserved_quantity == 2

    # Simulate the reservation expiring.
    order.reservation_expires_at = (
        datetime.now(timezone.utc) - timedelta(minutes=1)
    )
    db.commit()

    # Run the expiry service.
    expired_count = expire_reservations(db)

    assert expired_count >= 1

    # Check that stock has been restored.
    db.refresh(data["inventory"])
    assert data["inventory"].available_quantity == 10
    assert data["inventory"].reserved_quantity == 0

    # Check that the order is expired.
    db.refresh(order)
    assert order.status == "expired"

    # Check that the release transaction was recorded.
    transaction = db.execute(
        select(InventoryTransaction).where(
            InventoryTransaction.reference == str(order.order_id),
            InventoryTransaction.transaction_type == "reservation_release",
        )
    ).scalar_one()

    assert transaction.quantity_change == 2


def test_unexpired_reservation_is_not_released(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    # Keep the reservation expiry in the future.
    order.reservation_expires_at = (
        datetime.now(timezone.utc) + timedelta(minutes=5)
    )
    db.commit()

    expired_count = expire_reservations(db)



    db.refresh(data["inventory"])
    db.refresh(order)

    assert data["inventory"].available_quantity == 8
    assert data["inventory"].reserved_quantity == 2
    assert order.status == "pending"


def test_expired_reservation_is_not_released_twice(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    order.reservation_expires_at = (
        datetime.now(timezone.utc) - timedelta(minutes=1)
    )
    db.commit()

    # First execution releases the reservation.
    expire_reservations(db)

    db.refresh(data["inventory"])
    db.refresh(order)

    assert order.status == "expired"
    assert data["inventory"].available_quantity == 10
    assert data["inventory"].reserved_quantity == 0

    # Count release transactions for this order.
    transactions_before = db.execute(
        select(InventoryTransaction).where(
            InventoryTransaction.reference == str(order.order_id),
            InventoryTransaction.transaction_type == "reservation_release",
        )
    ).scalars().all()

    assert len(transactions_before) == 1

    # Second execution must not release the same reservation again.
    expire_reservations(db)

    db.refresh(data["inventory"])

    transactions_after = db.execute(
        select(InventoryTransaction).where(
            InventoryTransaction.reference == str(order.order_id),
            InventoryTransaction.transaction_type == "reservation_release",
        )
    ).scalars().all()

    assert data["inventory"].available_quantity == 10
    assert data["inventory"].reserved_quantity == 0
    assert len(transactions_after) == 1


def test_successful_payment_confirms_order(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    payment = process_payment(
        db=db,
        order_id=order.order_id,
        payment_method="upi",
        simulate_success=True,
    )

    db.refresh(order)

    assert payment.status == "success"
    assert payment.amount == Decimal("50.00")
    assert payment.transaction_id.startswith("SIM-")
    assert order.status == "confirmed"


def test_failed_payment_keeps_order_pending(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    payment = process_payment(
        db=db,
        order_id=order.order_id,
        payment_method="upi",
        simulate_success=False,
    )

    db.refresh(order)

    assert payment.status == "failed"
    assert payment.failure_reason is not None
    assert order.status == "pending"


def test_failed_payment_can_be_retried(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    first_payment = process_payment(
        db=db,
        order_id=order.order_id,
        payment_method="upi",
        simulate_success=False,
    )

    second_payment = process_payment(
        db=db,
        order_id=order.order_id,
        payment_method="card",
        simulate_success=True,
    )

    db.refresh(order)

    assert first_payment.status == "failed"
    assert second_payment.status == "success"
    assert order.status == "confirmed"


def test_expired_order_cannot_be_paid(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    order.reservation_expires_at = (
        datetime.now(timezone.utc) - timedelta(minutes=1)
    )
    db.commit()

    with pytest.raises(ValueError, match="reservation has expired"):
        process_payment(
            db=db,
            order_id=order.order_id,
            payment_method="upi",
        )

    assert db.execute(
        select(Payment).where(Payment.order_id == order.order_id)
    ).scalars().all() == []


def test_order_cannot_be_paid_twice(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    process_payment(
        db=db,
        order_id=order.order_id,
        payment_method="upi",
        simulate_success=True,
    )

    with pytest.raises(ValueError, match="status is confirmed"):
        process_payment(
            db=db,
            order_id=order.order_id,
            payment_method="card",
        )

    payments = db.execute(
        select(Payment).where(Payment.order_id == order.order_id)
    ).scalars().all()

    assert len(payments) == 1

def test_cancel_unpaid_order_releases_stock(db, order_test_data):
    data = order_test_data

    # Create an order with 2 reserved units.
    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    # Cancel the order.
    result = cancel_order(
        db=db,
        student=data["student"],
        order_id=order.order_id,
    )

    db.refresh(order)
    db.refresh(data["inventory"])

    # Verify order status.
    assert order.status == "cancelled"

    # Verify stock is released.
    assert data["inventory"].available_quantity == 10
    assert data["inventory"].reserved_quantity == 0

    # Verify cancellation response.
    assert result is not None

    # Verify inventory release transaction.
    transaction = db.execute(
        select(InventoryTransaction).where(
            InventoryTransaction.reference == str(order.order_id),
            InventoryTransaction.transaction_type == "reservation_release",
        )
    ).scalar_one()

    assert transaction.quantity_change == 2
def test_cancel_paid_order_sets_refund_pending(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    # Complete payment.
    payment = process_payment(
        db=db,
        order_id=order.order_id,
        payment_method="upi",
        simulate_success=True,
    )

    assert payment.status == "success"

    # Cancel the paid order.
    result = cancel_order(
        db=db,
        student=data["student"],
        order_id=order.order_id,
    )

    db.refresh(order)
    db.refresh(data["inventory"])

    receipt = db.execute(
        select(Receipt).where(Receipt.order_id == order.order_id)
    ).scalar_one()

    assert order.status == "cancelled"
    assert payment.status == "refunded"
    assert receipt.redemption_status == "void"

    from app.models.refund import Refund

    refund = db.execute(
        select(Refund).where(Refund.payment_id == payment.payment_id)
    ).scalar_one()

    assert refund.status == "success"
    assert refund.amount == payment.amount
    assert refund.transaction_id is not None

    assert data["inventory"].available_quantity == 10
    assert data["inventory"].reserved_quantity == 0

def test_cancel_order_with_pending_payment_is_rejected(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    # Create a payment awaiting gateway confirmation.
    from app.services.payment_service import create_pending_payment

    create_pending_payment(
        db=db,
        order_id=order.order_id,
        payment_method="upi",
    )

    with pytest.raises(HTTPException) as exc_info:
        cancel_order(
            db=db,
            student=data["student"],
            order_id=order.order_id,
        )

    assert exc_info.value.status_code == 409

    db.refresh(order)
    db.refresh(data["inventory"])

    assert order.status == "pending"
    assert data["inventory"].available_quantity == 8
    assert data["inventory"].reserved_quantity == 2
def test_cancel_collected_order_is_rejected(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    # Simulate an order that has already been collected.
    order.status = "collected"
    db.commit()

    with pytest.raises(HTTPException) as exc_info:
        cancel_order(
            db=db,
            student=data["student"],
            order_id=order.order_id,
        )

    assert exc_info.value.status_code == 409

    db.refresh(data["inventory"])

    # Stock must not be released a second time.
    assert data["inventory"].available_quantity == 8
    assert data["inventory"].reserved_quantity == 2

def test_student_cannot_cancel_another_students_order(db, order_test_data):
    data = order_test_data

    order = create_order(
        db=db,
        student_id=data["student"].student_id,
        pantry_id=data["pantry"].pantry_id,
        items=[
            type(
                "OrderItemInput",
                (),
                {
                    "product_id": data["product"].product_id,
                    "quantity": 2,
                },
            )()
        ],
    )

    # Create another student.
    unique_id = uuid4().hex

    another_user = User(
        name="Another Student",
        email=f"another-{unique_id}@example.com",
        password_hash="test-password",
        role="student",
    )
    db.add(another_user)
    db.flush()

    another_student = Student(
        user_id=another_user.user_id,
        university_id=data["student"].university_id,
        enrollment_number=f"ANOTHER-{unique_id}",
        verification_status="verified",
    )
    db.add(another_student)
    db.commit()

    with pytest.raises(HTTPException) as exc_info:
        cancel_order(
            db=db,
            student=another_student,
            order_id=order.order_id,
        )

    assert exc_info.value.status_code == 404

    db.refresh(order)
    db.refresh(data["inventory"])

    assert order.status == "pending"
    assert data["inventory"].available_quantity == 8
    assert data["inventory"].reserved_quantity == 2
