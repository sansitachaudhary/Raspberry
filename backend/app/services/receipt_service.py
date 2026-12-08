"""
Receipts: issued in the same transaction as a successful payment.

Numbers are gap-free and in issue order (RCPT-000001, RCPT-000002, ...). On PostgreSQL a
transaction-level advisory lock makes concurrent payments take turns for the next number; if the
payment rolls back, its number was never committed, so the next receipt reuses it. Other databases
(e.g. SQLite in a quick local test) have no advisory locks: there the unique constraint on
sequence_number still stops two receipts sharing a number, and the losing payment fails and can be
retried. SQLite also allows only one writer at a time, so this is rare in practice.

A receipt is voided (void_receipt) when its order is cancelled or refunded. Pickup refuses a void
receipt, and the student no longer gets its QR. A receipt that was already collected can't be voided.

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

    if db.get_bind().dialect.name == "postgresql":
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


class ReceiptAlreadyCollected(ValueError):
    """The goods were handed over, so the receipt can't be cancelled any more."""


def void_receipt(db: Session, order_id: int) -> Receipt | None:
    """
    Cancel an order's receipt so it can't be used at the counter. For the order cancel / refund flow.

    Returns the receipt (None if the order never got one, e.g. it was never paid).
    Voiding twice changes nothing. Raises ReceiptAlreadyCollected if the order was handed over.
    The caller should hold the order's row lock, and commits.
    """
    receipt = db.execute(
        select(Receipt).where(Receipt.order_id == order_id).with_for_update()
    ).scalar_one_or_none()
    if receipt is None or receipt.redemption_status == "void":
        return receipt
    if receipt.redemption_status == "redeemed":
        raise ReceiptAlreadyCollected(f"{receipt.receipt_number} was already collected, so it can't be voided")
    receipt.redemption_status = "void"
    db.flush()
    return receipt
