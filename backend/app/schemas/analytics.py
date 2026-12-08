from datetime import date, datetime
from decimal import Decimal
from pydantic import BaseModel, Field


class PantrySales(BaseModel):
    pantry_id: int
    pantry_name: str
    total_paid_sales: Decimal
    paid_orders: int
    average_order_value: Decimal


class DailySales(BaseModel):
    date: date
    total_paid_sales: Decimal
    paid_orders: int


class ProductSales(BaseModel):
    product_id: int
    product_name: str
    total_quantity_sold: int
    gross_item_sales: Decimal = Field(description="Sum of item subtotals before order-level discounts.")


class NearExpiryItem(BaseModel):
    product_id: int
    product_name: str
    pantry_id: int
    pantry_name: str
    batch_id: int
    recorded_batch_quantity: int = Field(description="Quantity recorded on the batch; reservations are not allocated by batch.")
    expiry_date: datetime
    days_remaining: int


class WasteItem(BaseModel):
    transaction_id: int
    product_id: int
    product_name: str
    pantry_id: int
    pantry_name: str
    quantity: int
    waste_type: str
    wastage_date: datetime | None
    reason: str | None


class ExpiredBatch(BaseModel):
    batch_id: int
    product_id: int
    product_name: str
    pantry_id: int
    pantry_name: str
    recorded_batch_quantity: int = Field(description="Quantity recorded on the batch; this is not a wastage transaction.")
    expiry_date: datetime


class OfferUsage(BaseModel):
    offer_id: int
    offer_name: str
    uses: int | None
    discount_amount: Decimal | None


class VerificationStats(BaseModel):
    total_registered_students: int
    email_verified_students: int
    unverified_students: int
    pending_supplementary_reviews: int
    approved_supplementary_documents: int
    rejected_supplementary_documents: int


class InventoryPage(BaseModel):
    items: list[NearExpiryItem] | list[WasteItem]
    total: int
    page: int
    page_size: int


class WasteReport(BaseModel):
    expired_batches: list[ExpiredBatch]
    expired_batch_total: int
    wastage_transactions: list[WasteItem]
    wastage_transaction_total: int
    page: int
    page_size: int


class OfferUsageReport(BaseModel):
    items: list[OfferUsage]
    total: int
    limitation: str | None = None
