"""
Load the frontend's demo world into the database, so the app in API mode
(VITE_APP_MODE=api) shows the same universities, pantries, products, stock and offers.

    cd backend
    alembic upgrade head
    python scripts/seed_demo.py

Creates demo accounts, all with the password below (local development only):
    arjun.sharma@gbu.ac.in       student, verified
    ananya.verma@gbu.ac.in       student, pending verification
    rohan.mehta@gbu.ac.in        student, rejected
    ramesh.pantry@campuspantry.demo  attendant
    kavya.ops@campuspantry.demo      admin

Data comes from scripts/demo_data.json (exported from frontend/src/data/mockData.ts).
Runs once: if the demo university already exists, nothing else is changed. Each run does make sure
the demo attendant (and the demo pantry manager from seed_verification.py, if present) is assigned
to their pantry: databases seeded before assignments existed need it.
"""
import json
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

import app.models  # noqa: E402,F401  (registers every model)
from app.core.config import settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.database.connection import SessionLocal  # noqa: E402
from app.models.hostel import Hostel  # noqa: E402
from app.models.inventory import Inventory  # noqa: E402
from app.models.inventory_batch import InventoryBatch  # noqa: E402
from app.models.offer import Offer  # noqa: E402
from app.models.pantry import Pantry  # noqa: E402
from app.models.pantry_assignment import PantryAssignment  # noqa: E402
from app.models.product import Product  # noqa: E402
from app.models.student import Student  # noqa: E402
from app.models.university import University  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import inventory_service as inv  # noqa: E402
from app.services.pantry_service import generate_qr_token  # noqa: E402

DEMO_PASSWORD = "password123"
DATA_FILE = Path(__file__).with_name("demo_data.json")
LOCAL_TZ = ZoneInfo(settings.PANTRY_TIMEZONE)


def parse_hours(text: str) -> tuple[time | None, time | None]:
    """'7:00 AM – 2:30 AM' -> (07:00, 02:30)."""
    parts = [p.strip() for p in text.replace("–", "-").split("-")]
    if len(parts) != 2:
        return None, None
    return (datetime.strptime(parts[0], "%I:%M %p").time(), datetime.strptime(parts[1], "%I:%M %p").time())


def end_of_local_day(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59), tzinfo=LOCAL_TZ).astimezone(timezone.utc)


# Demo pantry manager created by scripts/seed_verification.py, if that script was run.
DEMO_MANAGER_EMAIL = "meera.manager@campuspantry.demo"


def assign_demo_attendant(db, data: dict) -> None:
    """
    Assign the demo attendant (and the demo pantry manager, if that account exists) to the pantry
    the frontend's demo data gives the attendant. Managers and attendants only see their assigned
    pantries. Safe to run again. Commits.
    """
    staff = data["attendant"]
    pantry_code = next(p["code"] for p in data["pantries"] if p["id"] == staff["assignedPantryId"]).upper()
    pantry = db.scalar(select(Pantry).where(Pantry.code == pantry_code))
    if pantry is not None:
        for email in (staff["email"].lower(), DEMO_MANAGER_EMAIL):
            user = db.scalar(select(User).where(User.email == email))
            if user is None:
                continue
            exists = db.scalar(select(PantryAssignment).where(
                PantryAssignment.user_id == user.user_id, PantryAssignment.pantry_id == pantry.pantry_id))
            if exists is None:
                db.add(PantryAssignment(user_id=user.user_id, pantry_id=pantry.pantry_id))
                print(f"Assigned {user.name} to {pantry.name}.")
    db.commit()


def main() -> None:
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    db = SessionLocal()
    try:
        first_uni = data["universities"][0]["name"]
        if db.scalar(select(University).where(University.name == first_uni)):
            print(f"'{first_uni}' already exists: demo data is already loaded.")
            assign_demo_attendant(db, data)
            return

        now = datetime.now(timezone.utc)
        today = now.astimezone(LOCAL_TZ).date()
        uni_ids: dict[str, int] = {}
        hostel_ids: dict[str, int] = {}

        for u in data["universities"]:
            university = University(
                name=u["name"], short_name=u["shortName"], city=u["city"], email_domain=u["emailDomain"],
            )
            db.add(university)
            db.flush()
            uni_ids[u["id"]] = university.university_id
            for h in u["hostels"]:
                hostel = Hostel(university_id=university.university_id, name=h["name"])
                db.add(hostel)
                db.flush()
                hostel_ids[h["id"]] = hostel.hostel_id

        pantry_ids: dict[str, int] = {}
        for p in data["pantries"]:
            opening, closing = parse_hours(p["operatingHours"])
            pantry = Pantry(
                university_id=uni_ids[p["universityId"]],
                hostel_id=hostel_ids.get(p.get("hostelId") or ""),
                code=p["code"].upper(),
                name=p["name"],
                location=p["location"],
                opening_time=opening,
                closing_time=closing,
                qr_token=generate_qr_token(),
                is_active=p["status"] != "maintenance",
            )
            db.add(pantry)
            db.flush()
            pantry_ids[p["id"]] = pantry.pantry_id

        product_ids: dict[str, int] = {}
        prices: dict[str, float] = {}
        for p in data["products"]:
            product = Product(
                name=p["name"], description=p["description"], category=p["category"], is_active=p["isActive"],
            )
            db.add(product)
            db.flush()
            product_ids[p["id"]] = product.product_id
            prices[p["id"]] = p["sellingPrice"]

        stocked = expired_rows = 0
        for row in data["inventory"]:
            inventory = Inventory(
                pantry_id=pantry_ids[row["pantryId"]],
                product_id=product_ids[row["productId"]],
                selling_price=prices[row["productId"]],
                reorder_level=row["reorderThreshold"],
                available_quantity=0,
                reserved_quantity=0,   # the demo's reservations have no real orders behind them
            )
            db.add(inventory)
            db.flush()
            qty = row["availableQty"]
            if qty <= 0:
                continue
            expiry = date.fromisoformat(row["expiryDate"])
            if expiry < today:
                # stock_in refuses expired goods, so put the expired batch on the shelf directly.
                inventory.available_quantity += qty
                db.add(InventoryBatch(inventory_id=inventory.inventory_id, quantity=qty,
                                      expiry_date=end_of_local_day(expiry)))
                inv.record_movement(db, inventory, "stock_in", qty, user_id=None, notes="Demo seed (already expired)")
                expired_rows += 1
            else:
                inv.stock_in(db, inventory, quantity=qty, expiry_date=expiry, user_id=None, notes="Demo seed")
            stocked += 1

        for o in data["offers"]:
            valid_until = date.fromisoformat(o["validUntil"])
            if valid_until < today:
                valid_until = today + timedelta(days=30)
            db.add(Offer(
                name=o["title"],
                description=o["description"],
                code=o["code"].upper(),
                discount_type="percentage" if o["discountType"] == "percent" else "fixed",
                discount_value=o["discountValue"],
                min_order_amount=o["minOrderAmount"],
                max_discount_amount=o.get("maxDiscount"),
                student_exclusive=o["studentExclusive"],
                start_at=now - timedelta(minutes=1),
                end_at=end_of_local_day(valid_until),
                is_active=o["isActive"],
            ))

        password_hash = hash_password(DEMO_PASSWORD)
        for s in data["students"]:
            user = User(name=s["name"], email=s["email"].lower(), password_hash=password_hash, role="student")
            db.add(user)
            db.flush()
            verified = s["verificationStatus"] == "verified"
            db.add(Student(
                user_id=user.user_id,
                university_id=uni_ids[s["universityId"]],
                hostel_id=hostel_ids.get(s["hostelId"]),
                enrollment_number=s["studentRollNo"],
                verification_status=s["verificationStatus"],
                verification_method="seed" if verified else None,
                verified_at=now if verified else None,
                verification_valid_until=now + timedelta(days=365) if verified else None,
                institutional_email_verified=s["institutionalEmailVerified"],
                review_notes=s.get("rejectionReason"),
            ))
        for staff, role in ((data["attendant"], "attendant"), (data["admin"], "admin")):
            db.add(User(name=staff["name"], email=staff["email"].lower(), password_hash=password_hash, role=role))

        db.flush()
        assign_demo_attendant(db, data)
        print(
            f"Loaded {len(uni_ids)} universities, {len(hostel_ids)} hostels, {len(pantry_ids)} pantries, "
            f"{len(product_ids)} products, {stocked} stocked items ({expired_rows} already expired), "
            f"{len(data['offers'])} offers and {len(data['students']) + 2} demo accounts "
            f"(password: {DEMO_PASSWORD})."
        )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
