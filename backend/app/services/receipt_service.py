"""
Receipts: issued in the same transaction as a successful payment.

Numbers are gap-free and in issue order (RCPT-000001, RCPT-000002, ...). A transaction-level
advisory lock makes concurrent payments take turns for the next number; if the payment rolls
back, its number was never committed, so the next receipt reuses it.

The QR the student shows at the counter carries a random token, not the receipt number:
receipt numbers are sequential and easy to guess, the token is not.
"""
import secrets

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.order import Order
from app.models.receipt import Receipt

RECEIPT_PREFIX = "RCPT-"
QR_PREFIX = "SCP-RECEIPT:"
# Any fixed number works; it only has to differ from other advisory locks in the app.
_NUMBERING_LOCK_KEY = 7_204_311


def format_receipt_number(sequence_number: int) -> str:
    return f"{RECEIPT_PREFIX}{sequence_number:06d}"


def qr_payload(receipt: Receipt) -> str:
    return f"{QR_PREFIX}{receipt.qr_code_token}"


def token_from_scan(code: str) -> str:
    """Accepts the full QR text ('SCP-RECEIPT:<token>') or the bare token."""
    code = code.strip()
    if code.upper().startswith(QR_PREFIX):
        code = code[len(QR_PREFIX):]
    return code.strip()


def issue_receipt(db: Session, order: Order) -> Receipt:
    """
    Create the receipt for a paid order, or return the one it already has.
    The caller holds the order's row lock and commits.
    """
    existing = db.execute(
        select(Receipt).where(Receipt.order_id == order.order_id)
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _NUMBERING_LOCK_KEY})
    next_number = (db.scalar(select(func.max(Receipt.sequence_number))) or 0) + 1

    receipt = Receipt(
        order_id=order.order_id,
        sequence_number=next_number,
        receipt_number=format_receipt_number(next_number),
        qr_code_token=secrets.token_urlsafe(24),
        redemption_status="unused",
    )
    db.add(receipt)
    db.flush()
    return receipt
