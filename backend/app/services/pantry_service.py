"""Pantry lookup, QR codes, opening hours and campus access rules."""
import io
import secrets
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import qrcode
from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import get_current_student, require_verified_student
from app.models.pantry import Pantry
from app.models.pantry_assignment import PantryAssignment
from app.models.student import Student
from app.models.user import User
from app.schemas.pantry import PantryAdminResponse, PantryResponse

ADMIN_ROLES = ("admin", "pantry_manager")
STAFF_ROLES = ("admin", "pantry_manager", "attendant")
STOCK_ROLES = STAFF_ROLES   # roles that may count, receive and adjust stock


# ---------- QR codes ----------

def generate_qr_token() -> str:
    # 32 URL-safe chars: unguessable, so a QR can't be forged from the pantry code
    return secrets.token_urlsafe(24)


def qr_payload(pantry: Pantry) -> str:
    """The exact text encoded in the pantry's QR image."""
    return f"{settings.PANTRY_QR_PREFIX}{pantry.qr_token}"


def render_qr_png(payload: str) -> bytes:
    image = qrcode.make(payload, box_size=10, border=4)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def find_pantry_by_scan(db: Session, raw: str) -> Pantry | None:
    """Accepts scanned QR text ('SCP-PANTRY:<token>'), a bare token, or a typed code ('gbu-viv-01')."""
    value = raw.strip()
    prefix = settings.PANTRY_QR_PREFIX
    if prefix and value.upper().startswith(prefix.upper()):
        token = value[len(prefix):].strip()
        return db.scalar(select(Pantry).where(Pantry.qr_token == token))
    return db.scalar(
        select(Pantry).where(or_(Pantry.code == value.upper(), Pantry.qr_token == value))
    )


# ---------- Opening hours ----------

def is_pantry_open(pantry: Pantry, now: datetime | None = None) -> bool:
    if not pantry.is_active:
        return False
    opens, closes = pantry.opening_time, pantry.closing_time
    if opens is None or closes is None:
        return True   # no hours set = open 24 hours
    local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(settings.PANTRY_TIMEZONE)).time()
    if opens < closes:
        return opens <= local < closes
    # Hours run past midnight, e.g. 07:00 - 02:30
    return local >= opens or local < closes


# ---------- Lookup & access ----------

def get_pantry_or_404(db: Session, pantry_id: int) -> Pantry:
    pantry = db.get(Pantry, pantry_id)
    if pantry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pantry not found")
    return pantry


def verified_student_for(db: Session, user: User) -> Student:
    """Same checks as the require_verified_student dependency, callable inside a route."""
    return require_verified_student(get_current_student(user), db)


def ensure_can_view_pantry(db: Session, user: User, pantry: Pantry) -> None:
    """Students: verified, same campus, pantry active. Staff: any pantry."""
    if user.role == "student":
        student = verified_student_for(db, user)
        if student.university_id != pantry.university_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This pantry belongs to another campus")
        if not pantry.is_active:
            raise HTTPException(status.HTTP_409_CONFLICT, "This pantry is currently unavailable")
        return
    if user.role not in STAFF_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission for this action")


# ---------- Which pantries a staff member may manage ----------

def attendant_pantry_ids(db: Session, user: User) -> set[int]:
    """Pantries this attendant is assigned to (admins assign them: /admin/attendants)."""
    return set(db.scalars(
        select(PantryAssignment.pantry_id).where(PantryAssignment.user_id == user.user_id)
    ))


def managed_pantry_ids(db: Session, user: User) -> set[int] | None:
    """None means every pantry (admins, pantry managers)."""
    if user.role in ADMIN_ROLES:
        return None
    if user.role == "attendant":
        return attendant_pantry_ids(db, user)
    return set()


def ensure_can_manage_pantry(db: Session, user: User, pantry_id: int) -> None:
    allowed = managed_pantry_ids(db, user)
    if allowed is not None and pantry_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You are not assigned to this pantry")


# ---------- Responses ----------

def to_public(pantry: Pantry) -> PantryResponse:
    response = PantryResponse.model_validate(pantry)
    response.is_open_now = is_pantry_open(pantry)
    return response


def to_admin(pantry: Pantry) -> PantryAdminResponse:
    response = PantryAdminResponse.model_validate(pantry)
    response.is_open_now = is_pantry_open(pantry)
    response.qr_payload = qr_payload(pantry)
    return response
