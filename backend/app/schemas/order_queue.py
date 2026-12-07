"""Pantry order queue, pickup and receipt responses."""
from datetime import datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from app.schemas.order import OrderItemCreate
from app.schemas.payment import PaymentResponse

# confirmed = paid, being packed; ready = waiting at the counter; collected = handed over.
QueueStatus = Literal["confirmed", "ready", "collected"]


class OrderLine(BaseModel):
    product_id: int
    product_name: str
    quantity: int
    unit_price: Decimal
    subtotal: Decimal


class OrderView(BaseModel):
    """One order, as the student who placed it or the pantry counter sees it."""
    order_id: int
    status: str
    pantry_id: int
    pantry_name: str
    pantry_location: str | None
    student_name: str
    enrollment_number: str
    receipt_number: str | None
    subtotal: Decimal
    discount_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    item_count: int
    # paid | pending | failed | unpaid (from the latest payment attempt)
    payment_status: str
    payment_method: str | None
    transaction_id: str | None
    created_at: datetime | None
    reservation_expires_at: datetime | None
    ready_at: datetime | None
    collected_at: datetime | None
    collected_by: int | None
    collected_by_name: str | None
    items: list[OrderLine]


class PlaceOrderRequest(BaseModel):
    pantry_id: int = Field(gt=0)
    items: list[OrderItemCreate] = Field(min_length=1, max_length=50)
    promo_code: str | None = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def unique_products(self) -> Self:
        ids = [item.product_id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("A product can only appear once in an order")
        return self


class DemoPaymentRequest(BaseModel):
    payment_method: Literal["upi", "card", "net_banking", "wallet"]
    simulate_success: bool = True


class DemoPaymentResult(BaseModel):
    payment: PaymentResponse
    order: OrderView


class PickupRequest(BaseModel):
    """Used for both looking up a scanned receipt and confirming the pickup."""
    code: str = Field(
        min_length=1, max_length=300,
        description="Text from the student's receipt QR ('SCP-RECEIPT:<token>') or the bare token",
    )
    pantry_id: int | None = Field(
        default=None, gt=0,
        description="The counter's pantry: rejects a receipt for a different pantry",
    )


class ReceiptDetail(BaseModel):
    receipt_id: int
    receipt_number: str
    order_id: int
    redemption_status: str
    issued_at: datetime | None
    redeemed_at: datetime | None
    # Only the student who owns the order gets the QR. Staff see the receipt without it.
    qr_payload: str | None
    order_status: str
    pantry_id: int
    pantry_name: str
    pantry_code: str | None
    student_name: str
    enrollment_number: str
    payment_method: str | None
    transaction_id: str | None
    items: list[OrderLine]
    subtotal: Decimal
    discount_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    ready_at: datetime | None
    collected_at: datetime | None
