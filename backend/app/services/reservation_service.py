
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.order import Order
from app.models.inventory import Inventory
from app.models.inventory_transaction import InventoryTransaction
from app.services.notification_service import notify


def expire_reservations(
    db: Session,
    batch_size: int = 100,
) -> int:
    """
    Expire pending orders whose reservations have timed out.

    Restore their reserved stock to available stock and
    record an inventory transaction for each released item.

    Returns the number of orders expired.
    """

    now = datetime.now(timezone.utc)

    try:
        # Find expired pending orders and lock them.
        # SKIP LOCKED prevents another worker from processing
        # orders that are already locked by this worker.
        expired_orders = db.execute(
            select(Order)
            .where(
                Order.status == "pending",
                Order.reservation_expires_at <= now,
            )
            .order_by(Order.order_id)
            .limit(batch_size)
            .options(selectinload(Order.items))
            .with_for_update(skip_locked=True)
        ).scalars().all()

        expired_count = 0

        for order in expired_orders:

            # Lock inventory rows in a consistent order.
            product_ids = sorted(
                item.product_id for item in order.items
            )

            inventory_rows = db.execute(
                select(Inventory)
                .where(
                    Inventory.pantry_id == order.pantry_id,
                    Inventory.product_id.in_(product_ids),
                )
                .order_by(Inventory.inventory_id)
                .with_for_update()
            ).scalars().all()

            inventory_by_product = {
                inventory.product_id: inventory
                for inventory in inventory_rows
            }

            # Restore stock for every order item.
            for item in order.items:
                inventory = inventory_by_product.get(item.product_id)

                if inventory is None:
                    raise ValueError(
                        f"Inventory not found for product {item.product_id} "
                        f"in order {order.order_id}"
                    )

                if inventory.reserved_quantity < item.quantity:
                    raise ValueError(
                        f"Reserved stock is insufficient for product "
                        f"{item.product_id} in order {order.order_id}"
                    )

                inventory.reserved_quantity -= item.quantity
                inventory.available_quantity += item.quantity

                db.add(
                    InventoryTransaction(
                        inventory_id=inventory.inventory_id,
                        transaction_type="reservation_release",
                        quantity_change=item.quantity,
                        reference=str(order.order_id),
                        notes="Stock released after reservation expiry",
                    )
                )

            # Mark the order as expired.
            order.status = "expired"
            notify(db, order.student.user_id, "order_expired", "Order reservation expired",
                   f"Order reference #{order.order_id} expired and its reserved items were released. Check your payment status for any payment update.",
                   "order", order.order_id)
            expired_count += 1

        # Commit stock updates, transactions and order statuses together.
        db.commit()

        return expired_count

    except Exception:
        db.rollback()
        raise
