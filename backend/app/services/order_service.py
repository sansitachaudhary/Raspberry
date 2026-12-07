
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session, selectinload

from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.inventory import Inventory
from app.models.inventory_transaction import InventoryTransaction
from app.models.product import Product
from app.models.pantry import Pantry
from app.models.student import Student
from app.services import inventory_service
from app.services import offer_service


# How long a student has to complete payment
RESERVATION_MINUTES = 10

# No discount or tax is applied until the offers and tax
# rules are integrated.
ZERO_AMOUNT = Decimal("0.00")


def create_order(
    db: Session,
    student_id: int,
    pantry_id: int,
    items: list,
    idempotency_key: str | None = None,
    promo_code: str | None = None,
) -> Order:
    """
    Create an order and reserve the required inventory.

    All database changes happen inside one transaction.
    """

    if not items:
        raise ValueError("Order must contain at least one item")

    # Validate product IDs and quantities.
    product_ids = [item.product_id for item in items]

    if len(product_ids) != len(set(product_ids)):
        raise ValueError("Duplicate products are not allowed")

    for item in items:
        if item.quantity <= 0:
            raise ValueError("Item quantity must be greater than zero")

    # Create a consistent representation of the requested items.
    requested_items = sorted(
        (item.product_id, item.quantity)
        for item in items
    )

    # Generate a key if the client did not supply one.
    idempotency_key = idempotency_key or str(uuid4())

    
    try:
    # Acquire a PostgreSQL transaction-level lock for this idempotency key.
        db.execute(
            text("""
                SELECT pg_advisory_xact_lock(
                    hashtextextended(:idempotency_key, 0)
                )
            """),
            {"idempotency_key": idempotency_key},
        )

        # Check whether this request has already been processed.
        # Check whether this request has already been processed.
        existing_order = db.execute(
            select(Order)
            .where(Order.idempotency_key == idempotency_key)
            .options(selectinload(Order.items))
        ).scalar_one_or_none()

        if existing_order:
            if existing_order.student_id != student_id:
                raise ValueError(
                    "Idempotency key already belongs to another user"
                )

            # Check whether the repeated request has the same details.
            existing_items = sorted(
                (item.product_id, item.quantity)
                for item in existing_order.items
            )

            if (
                existing_order.pantry_id != pantry_id
                or existing_items != requested_items
            ):
                raise ValueError(
                    "Idempotency key was already used with different order details"
                )

            # Release the transaction-level advisory lock.
            # Release the transaction-level advisory lock.
            db.commit()

            # Reload the order after commit so its attributes are available.
            existing_order = db.execute(
                select(Order)
                .where(Order.order_id == existing_order.order_id)
                .options(selectinload(Order.items))
            ).scalar_one()

            return existing_order


        # Check pantry availability.
        pantry = db.execute(
            select(Pantry)
            .where(Pantry.pantry_id == pantry_id)
            .with_for_update()
        ).scalar_one_or_none()

        if pantry is None:
            raise ValueError("Pantry not found")

        if not pantry.is_active:
            raise ValueError("This pantry is currently unavailable")

        
        # Lock inventory rows in a consistent order to reduce deadlocks.
        inventory_rows = db.execute(
            select(Inventory)
            .where(
                Inventory.pantry_id == pantry_id,
                Inventory.product_id.in_(product_ids),
            )
            .order_by(Inventory.inventory_id)
            .with_for_update()
        ).scalars().all()

        inventory_by_product = {
            inventory.product_id: inventory
            for inventory in inventory_rows
        }

        # Fetch product information.
        products = db.execute(
            select(Product).where(
                Product.product_id.in_(product_ids)
            )
        ).scalars().all()

        products_by_id = {
            product.product_id: product
            for product in products
        }

        subtotal = ZERO_AMOUNT
        order_items = []
        inventory_transactions = []

        # Validate products, stock and prices.
        for item in items:
            product = products_by_id.get(item.product_id)
            inventory = inventory_by_product.get(item.product_id)

            if product is None or not product.is_active:
                raise ValueError(
                    f"Product {item.product_id} is unavailable"
                )

            if inventory is None:
                raise ValueError(
                    f"Product {product.name} is not available in this pantry"
                )

            # Expired units stay on the shelf until written off, but can't be sold.
            sellable = inventory_service.sellable_quantity(db, inventory)
            if sellable < item.quantity:
                raise ValueError(
                    f"Insufficient stock for {product.name}. "
                    f"Available: {sellable}"
                )

            unit_price = Decimal(inventory.selling_price).quantize(
                Decimal("0.01"),
                rounding=ROUND_HALF_UP,
            )

            item_subtotal = (
                unit_price * item.quantity
            ).quantize(Decimal("0.01"))

            subtotal += item_subtotal

            # Reserve stock.
            inventory.available_quantity -= item.quantity
            inventory.reserved_quantity += item.quantity

            order_items.append(
                OrderItem(
                    product_id=product.product_id,
                    quantity=item.quantity,
                    unit_price=unit_price,
                    subtotal=item_subtotal,
                )
            )

            inventory_transactions.append(
                InventoryTransaction(
                    inventory_id=inventory.inventory_id,
                    transaction_type="reservation",
                    quantity_change=-item.quantity,
                    reference=idempotency_key,
                    notes="Stock reserved for pending order",
                )
            )

        subtotal = subtotal.quantize(Decimal("0.01"))

        discount_amount = ZERO_AMOUNT
        tax_amount = ZERO_AMOUNT

        # Promo codes are checked and priced on the server, never trusted from the client.
        if promo_code and promo_code.strip():
            student = db.get(Student, student_id)
            check = offer_service.validate_promo(
                db, user=student.user, pantry=pantry, code=promo_code, items=items,
            )
            if not check.valid:
                raise ValueError(check.reason or "This promo code can't be used")
            discount_amount = check.discount_amount

        total_amount = (
            subtotal - discount_amount + tax_amount
        ).quantize(Decimal("0.01"))

        if total_amount <= 0:
            raise ValueError("The order total must be more than zero")

        # Create order.
        order = Order(
            student_id=student_id,
            pantry_id=pantry_id,
            idempotency_key=idempotency_key,
            subtotal=subtotal,
            discount_amount=discount_amount,
            tax_amount=tax_amount,
            total_amount=total_amount,
            status="pending",
            reservation_expires_at=(
                datetime.now(timezone.utc)
                + timedelta(minutes=RESERVATION_MINUTES)
            ),
        )

        order.items = order_items

        db.add(order)
        db.flush()

        # Attach the order ID to inventory transaction references.
        for transaction in inventory_transactions:
            transaction.reference = str(order.order_id)
            db.add(transaction)

        db.commit()

        # Reload the order and its items.
        created_order = db.execute(
            select(Order)
            .where(Order.order_id == order.order_id)
            .options(selectinload(Order.items))
        ).scalar_one()

        return created_order

    except Exception:
        db.rollback()
        raise
