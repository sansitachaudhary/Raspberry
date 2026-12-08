"""
Student-verification demo data: the simulated university registry (FR-05)
and a pantry-manager account.

Safe to run any number of times: missing rows are added, existing rows are
updated to match this file, and nothing is duplicated or deleted.

    cd backend
    alembic upgrade head
    python scripts/seed_demo.py           # Backend 2: universities, pantries, products, demo accounts
    python scripts/seed_verification.py   # this script

To test ID-card upload: register with one of the "free" enrollment numbers
below, then make a matching card:
    python scripts/make_test_id_card.py "Test Student" GBU2026001
"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

import app.models  # noqa: E402,F401  (registers every model)
from app.core.security import hash_password  # noqa: E402
from app.database.connection import SessionLocal  # noqa: E402
from app.models.student_registry import StudentRegistryRecord  # noqa: E402
from app.models.university import University  # noqa: E402
from app.models.user import User  # noqa: E402

DEMO_PASSWORD = "password123"   # local development only
GBU = "Gautam Buddha University"
AMITY = "Amity University Noida"

# (university, enrollment number, full name, programme, course ends)
REGISTRY = [
    # the demo students created by seed_demo.py
    (GBU, "22/ICS/041", "Arjun Sharma", "Integrated B.Tech CSE", date(2027, 7, 31)),
    (GBU, "23/IMB/018", "Ananya Verma", "Integrated MBA", date(2028, 7, 31)),
    (GBU, "21/IME/089", "Rohan Mehta", "Integrated M.Tech ECE", date(2026, 7, 31)),  # course ended
    # free identities: nobody is registered with these yet
    (GBU, "GBU2026001", "Test Student", "B.Tech CSE", date(2027, 7, 31)),     # matching card -> verified
    (GBU, "GBU2026002", "Priya Singh", "BBA", date(2028, 7, 31)),
    (GBU, "GBU2020001", "Old Graduate", "B.Tech ME", date(2024, 7, 31)),      # course ended -> rejected
    (AMITY, "A2026001", "Neha Gupta", "B.Com", date(2027, 7, 31)),
]

# (name, email, role): seed_demo.py already creates an admin and an attendant
STAFF = [
    ("Meera Iyer", "meera.manager@campuspantry.demo", "pantry_manager"),
]


def main() -> None:
    db = SessionLocal()
    try:
        universities = {u.name: u for u in db.scalars(select(University))}
        added = updated = 0
        missing: set[str] = set()

        for uni_name, enrollment, full_name, program, valid_until in REGISTRY:
            university = universities.get(uni_name)
            if university is None:
                missing.add(uni_name)
                continue

            enrollment = enrollment.strip().upper()   # same rule as registration
            record = db.scalar(select(StudentRegistryRecord).where(
                StudentRegistryRecord.university_id == university.university_id,
                StudentRegistryRecord.enrollment_number == enrollment,
            ))
            if record is None:
                db.add(StudentRegistryRecord(
                    university_id=university.university_id,
                    enrollment_number=enrollment,
                    full_name=full_name,
                    program=program,
                    valid_until=valid_until,
                ))
                added += 1
            else:
                record.full_name, record.program, record.valid_until = full_name, program, valid_until
                updated += 1

        staff_added = 0
        for name, email, role in STAFF:
            if db.scalar(select(User).where(User.email == email)) is None:
                db.add(User(name=name, email=email, password_hash=hash_password(DEMO_PASSWORD), role=role))
                staff_added += 1

        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    print(f"Registry: {added} added, {updated} updated. Staff accounts added: {staff_added} "
          f"(password: {DEMO_PASSWORD}).")
    if missing:
        print(f"Skipped {', '.join(sorted(missing))}: not in the database. Run scripts/seed_demo.py first.")


if __name__ == "__main__":
    main()
