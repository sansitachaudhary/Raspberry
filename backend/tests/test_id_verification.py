import io
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy.orm import Session
from sqlalchemy import select
from app.models.notification import Notification
from app.core.config import settings
from app.core.security import create_access_token
from app.database.connection import engine, get_db
from app.main import app
from app.models.student import Student
from app.models.student_registry import StudentRegistryRecord
from app.models.university import University
from app.models.user import User
from app.services import id_verification
from app.services.id_matching import match_id_card
from app.services.id_storage import delete_id_image, read_and_validate_id_image, save_id_image
from app.services.ocr import extract_text, ocr_available

CARD_TEXT = "GAUTAM BUDDHA UNIVERSITY\nName: Rahul Sharma\nEnrollment No: {roll}\n"


# ---------- fixtures and helpers ----------

@pytest.fixture
def db():
    """Each test runs in a transaction that is rolled back: the real database never changes."""
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    """Saved ID photos go to a temporary folder, not the real uploads/ folder."""
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def student(db):
    tag = uuid4().hex[:8]
    university = University(name=f"ID Test University {tag}")
    user = User(name="Rahul Sharma", email=f"rahul-{tag}@example.com", password_hash="x", role="student")
    db.add_all([university, user])
    db.flush()
    student = Student(user_id=user.user_id, university_id=university.university_id,
                      enrollment_number=f"TEST{tag.upper()}", verification_status="pending")
    db.add(student)
    db.flush()
    return student


def add_registry(db, student, name="Rahul Sharma", valid_until=date(2030, 7, 31)):
    db.add(StudentRegistryRecord(university_id=student.university_id,
                                 enrollment_number=student.enrollment_number,
                                 full_name=name, valid_until=valid_until))
    db.flush()


def image_upload(fmt="PNG") -> UploadFile:
    buffer = io.BytesIO()
    Image.new("RGB", (400, 250), "white").save(buffer, format=fmt)
    buffer.seek(0)
    return UploadFile(filename="card", file=buffer)


def fake_ocr(monkeypatch, text):
    """Skip Tesseract: pretend OCR read exactly this text."""
    monkeypatch.setattr(id_verification, "extract_text", lambda image: text)


# ---------- upload storage ----------

def test_valid_image_is_accepted():
    assert read_and_validate_id_image(image_upload("JPEG")).mode == "RGB"


@pytest.mark.parametrize("content", [b"", b"this is not an image"])
def test_empty_or_fake_file_is_rejected(content):
    with pytest.raises(HTTPException) as exc:
        read_and_validate_id_image(UploadFile(filename="x.png", file=io.BytesIO(content)))
    assert exc.value.status_code == 400


def test_oversized_file_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 1)
    with pytest.raises(HTTPException) as exc:
        read_and_validate_id_image(UploadFile(filename="x.png", file=io.BytesIO(b"x" * (1024 * 1024 + 1))))
    assert exc.value.status_code == 413


def test_unsupported_format_is_rejected():
    with pytest.raises(HTTPException) as exc:
        read_and_validate_id_image(image_upload("GIF"))
    assert exc.value.status_code == 415


def test_saved_image_is_png_and_can_be_deleted(upload_dir):
    path = save_id_image(Image.new("RGB", (100, 100)), student_id=1)
    assert path.endswith(".png")
    assert Path(path).parent == upload_dir.resolve()
    delete_id_image(path)
    assert not Path(path).exists()


def test_delete_never_touches_files_outside_upload_dir(upload_dir, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "keep.txt"
    outside.write_text("keep me")
    delete_id_image(str(outside))
    assert outside.exists()


# ---------- registry matching ----------

def test_exact_match_is_verified(db, student):
    add_registry(db, student)
    result = match_id_card(db, student, CARD_TEXT.format(roll=student.enrollment_number))
    assert result.decision == "verified"
    assert result.score == 100


def test_wrong_name_is_rejected(db, student):
    add_registry(db, student, name="Priya Verma")
    result = match_id_card(db, student, CARD_TEXT.format(roll=student.enrollment_number))
    assert result.decision == "rejected"


def test_missing_registry_record_goes_to_review(db, student):
    result = match_id_card(db, student, CARD_TEXT.format(roll=student.enrollment_number))
    assert result.decision == "under_review"


def test_unreadable_card_goes_to_review(db, student):
    assert match_id_card(db, student, None).decision == "under_review"


def test_finished_course_is_rejected_without_appeal(db, student):
    add_registry(db, student, valid_until=date.today() - timedelta(days=1))
    result = match_id_card(db, student, CARD_TEXT.format(roll=student.enrollment_number))
    assert result.decision == "rejected"
    assert result.appealable is False


# ---------- full upload flow ----------

def test_matching_card_verifies_student_without_storing_photo(db, student, upload_dir, monkeypatch):
    add_registry(db, student, valid_until=date(2027, 7, 31))
    fake_ocr(monkeypatch, CARD_TEXT.format(roll=student.enrollment_number))

    attempt = id_verification.verify_with_id_card(db, student, image_upload())

    assert attempt.status == "verified"
    assert student.verification_status == "verified"
    assert student.verification_attempts == 1
    # never valid beyond the course end date in the registry
    assert student.verification_valid_until < datetime(2027, 8, 1, tzinfo=timezone.utc)
    assert attempt.document_path is None
    assert not any(upload_dir.iterdir())


def test_unclear_card_keeps_photo_for_admin(db, student, upload_dir, monkeypatch):
    fake_ocr(monkeypatch, CARD_TEXT.format(roll=student.enrollment_number))   # no registry record

    attempt = id_verification.verify_with_id_card(db, student, image_upload())

    assert attempt.status == "under_review"
    assert Path(attempt.document_path).exists()


def test_last_failed_attempt_goes_to_review_instead_of_rejection(db, student, upload_dir, monkeypatch):
    add_registry(db, student, name="Priya Verma")
    fake_ocr(monkeypatch, CARD_TEXT.format(roll=student.enrollment_number))
    student.verification_attempts = settings.MAX_VERIFICATION_ATTEMPTS - 1
    db.flush()   # the service re-reads the row from the DB, so save the change first

    attempt = id_verification.verify_with_id_card(db, student, image_upload())

    assert attempt.status == "under_review"


def test_bad_file_does_not_use_an_attempt(db, student):
    with pytest.raises(HTTPException):
        id_verification.verify_with_id_card(db, student, UploadFile(filename="x", file=io.BytesIO(b"nope")))
    assert student.verification_attempts == 0


def test_verified_student_cannot_upload_again(db, student, upload_dir):
    student.verification_status = "verified"
    db.flush()
    with pytest.raises(HTTPException) as exc:
        id_verification.verify_with_id_card(db, student, image_upload())
    assert exc.value.status_code == 409



def student_notifications(db, student):
    return db.scalars(select(Notification).where(Notification.user_id == student.user_id)).all()


@pytest.mark.parametrize("registry_name, expected_type", [
    ("Rahul Sharma", "id_card_verification_approved"),       # card matches -> verified
    (None, "id_card_verification_under_review"),             # no registry record -> review
    ("Priya Verma", "id_card_verification_rejected"),        # different name -> rejected
])
def test_student_is_notified_of_the_automatic_result(db, student, upload_dir, monkeypatch,
                                                     registry_name, expected_type):
    if registry_name:
        add_registry(db, student, name=registry_name)
    fake_ocr(monkeypatch, CARD_TEXT.format(roll=student.enrollment_number))

    attempt = id_verification.verify_with_id_card(db, student, image_upload())

    [notice] = student_notifications(db, student)
    assert notice.notification_type == expected_type
    assert notice.related_entity_id == attempt.attempt_id


def test_rejection_notice_tells_the_student_why(db, student, upload_dir, monkeypatch):
    add_registry(db, student, valid_until=date.today() - timedelta(days=1))
    fake_ocr(monkeypatch, CARD_TEXT.format(roll=student.enrollment_number))

    id_verification.verify_with_id_card(db, student, image_upload())

    [notice] = student_notifications(db, student)
    assert "course has ended" in notice.message


def test_failed_upload_sends_no_notification(db, student):
    with pytest.raises(HTTPException):
        id_verification.verify_with_id_card(db, student, UploadFile(filename="x", file=io.BytesIO(b"nope")))
    assert student_notifications(db, student) == []

    
# ---------- real OCR (skipped if Tesseract isn't installed) ----------

@pytest.mark.skipif(not ocr_available(), reason="Tesseract is not installed")

def load_font(size: int):
    """Arial on Windows, DejaVu on Linux (CI), else Pillow's built-in font."""
    for name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)

def test_ocr_reads_a_generated_card():
    card = Image.new("RGB", (1000, 300), "white")
    draw = ImageDraw.Draw(card)
    font = load_font(40)
    draw.text((40, 60), "Name: Rahul Sharma", font=font, fill="black")
    draw.text((40, 160), "Enrollment No: 2026CS123", font=font, fill="black")

    text = extract_text(card)

    assert "Rahul Sharma" in text
    assert "2026CS123" in text


# ---------- admin review ----------

@pytest.fixture
def client(db):
    """API client that uses the test transaction, so nothing is saved for real."""
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


def auth_header(db, role) -> dict:
    user = User(name=f"Test {role}", email=f"{role}-{uuid4().hex[:8]}@example.com",
                password_hash="x", role=role)
    db.add(user)
    db.flush()
    token, _ = create_access_token(user.user_id, user.role)
    return {"Authorization": f"Bearer {token}"}


def pending_attempt(db, student, monkeypatch):
    fake_ocr(monkeypatch, CARD_TEXT.format(roll=student.enrollment_number))   # no registry -> review
    return id_verification.verify_with_id_card(db, student, image_upload())


def test_admin_approval_verifies_student_and_deletes_photo(db, client, student, upload_dir, monkeypatch):
    attempt = pending_attempt(db, student, monkeypatch)
    photo = Path(attempt.document_path)

    r = client.get(f"/api/v1/admin/verifications/{attempt.attempt_id}/document",
                   headers=(admin := auth_header(db, "admin")))
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"

    r = client.post(f"/api/v1/admin/verifications/{attempt.attempt_id}/approve", headers=admin)

    assert r.status_code == 200
    db.refresh(student)
    assert student.verification_status == "verified"
    assert not photo.exists()


def test_admin_rejection_shows_reason_to_student(db, client, student, upload_dir, monkeypatch):
    attempt = pending_attempt(db, student, monkeypatch)

    r = client.post(f"/api/v1/admin/verifications/{attempt.attempt_id}/reject",
                    json={"reason": "Photo is blurry, please upload again"},
                    headers=auth_header(db, "admin"))

    assert r.status_code == 200
    db.refresh(student)
    assert student.verification_status == "rejected"
    assert student.review_notes == "Photo is blurry, please upload again"


def test_students_cannot_use_admin_endpoints(db, client, student, upload_dir, monkeypatch):
    attempt = pending_attempt(db, student, monkeypatch)

    r = client.post(f"/api/v1/admin/verifications/{attempt.attempt_id}/approve",
                    headers=auth_header(db, "student"))

    assert r.status_code == 403


def test_admin_can_view_pending_verifications(
    db, client, student, upload_dir, monkeypatch
):
    attempt = pending_attempt(db, student, monkeypatch)

    response = client.get(
        "/api/v1/admin/verifications/pending",
        headers=auth_header(db, "admin"),
    )

    assert response.status_code == 200

    results = response.json()
    assert len(results) == 1
    assert results[0]["attempt_id"] == attempt.attempt_id
    assert results[0]["student_id"] == student.student_id
    assert results[0]["student_name"] == "Rahul Sharma"


def test_student_cannot_view_pending_verifications(db, client):
    response = client.get(
        "/api/v1/admin/verifications/pending",
        headers=auth_header(db, "student"),
    )

    assert response.status_code == 403


def test_student_cannot_access_private_id_document(
    db, client, student, upload_dir, monkeypatch
):
    attempt = pending_attempt(db, student, monkeypatch)

    response = client.get(
        f"/api/v1/admin/verifications/{attempt.attempt_id}/document",
        headers=auth_header(db, "student"),
    )

    assert response.status_code == 403
def test_admin_cannot_approve_attempt_if_student_status_changed(
    db, client, student, upload_dir, monkeypatch
):
    attempt = pending_attempt(db, student, monkeypatch)

    # Simulate the student being verified through another process.
    student.verification_status = "verified"
    db.commit()

    response = client.post(
        f"/api/v1/admin/verifications/{attempt.attempt_id}/approve",
        headers=auth_header(db, "admin"),
    )

    assert response.status_code == 409

    db.refresh(student)
    db.refresh(attempt)

    assert student.verification_status == "verified"
    assert attempt.status == "under_review"