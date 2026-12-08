
import io
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from PIL import Image, ImageOps, UnidentifiedImageError
from rapidfuzz import fuzz
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.models.student import Student
from app.models.student_registry import StudentRegistryRecord
from app.core.config import settings
import pytesseract
pytesseract.pytesseract.tesseract_cmd = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)
import re
ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_IMAGE_DIMENSION = 8000


def save_id_card_upload(upload: UploadFile, student_id: int) -> str:
    """
    Validate and securely save a student's college ID image.

    The uploaded image is re-encoded as JPEG to remove unnecessary
    metadata and avoid trusting the original filename or extension.
    """

    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024

    try:
        upload.file.seek(0)
        image_bytes = upload.file.read(max_bytes + 1)

        if not image_bytes:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Uploaded image is empty",
            )

        if len(image_bytes) > max_bytes:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"Image must not exceed {settings.MAX_UPLOAD_MB} MB",
            )

        # Verify that the content is actually a supported image.
        try:
            with Image.open(io.BytesIO(image_bytes)) as image:
                if image.format not in ALLOWED_IMAGE_FORMATS:
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST,
                        "Only JPEG, PNG and WEBP images are supported",
                    )

                if (
                    image.width > MAX_IMAGE_DIMENSION
                    or image.height > MAX_IMAGE_DIMENSION
                ):
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST,
                        "Image dimensions are too large",
                    )

                image.verify()

            # Reopen after verify() and normalize orientation and color.
            with Image.open(io.BytesIO(image_bytes)) as image:
                image = ImageOps.exif_transpose(image)
                image = image.convert("RGB")

                output = io.BytesIO()
                image.save(output, format="JPEG", quality=90, optimize=True)

        except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Uploaded file is not a valid image",
            )

        # Generate a random filename. Never trust the original filename.
        upload_dir = Path(settings.UPLOAD_DIR)
        upload_dir.mkdir(parents=True, exist_ok=True)

        filename = f"student_{student_id}_{uuid.uuid4().hex}.jpg"
        file_path = upload_dir / filename

        with file_path.open("xb") as saved_file:
            saved_file.write(output.getvalue())

        return str(file_path)

    finally:
        upload.file.seek(0)


def extract_id_card_text(document_path: str) -> str:
    """
    Extract text from a validated college ID image using Tesseract OCR.
    """

    try:
        with Image.open(document_path) as image:
            image = ImageOps.exif_transpose(image)
            image = image.convert("L")

            # Enlarge image for better OCR recognition.
            image = image.resize(
                (image.width * 2, image.height * 2),
                Image.Resampling.LANCZOS
            )

            # Improve contrast using binary thresholding.
            image = image.point(
                lambda pixel: 255 if pixel > 160 else 0
            )

            custom_config = "--oem 3 --psm 6"
            extracted_text = pytesseract.image_to_string(
                image,
                config=custom_config,
)

        return extracted_text.strip()

    except pytesseract.TesseractNotFoundError:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "OCR engine is not configured correctly",
        )

    except (OSError, pytesseract.TesseractError):
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "Unable to process the uploaded ID image",
        )



def extract_id_card_fields(raw_text: str) -> dict:
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]

    extracted = {
        "name": None,
        "enrollment_number": None,
    }

    for line in lines:
        if extracted["name"] is None:
            name_match = re.search(
                r"(?:Student\s+Name|Name)\s*[:\-]\s*(.+)",
                line,
                re.IGNORECASE,
            )
            if name_match:
                extracted["name"] = name_match.group(1).strip()

        if extracted["enrollment_number"] is None:
            enrollment_match = re.search(
                r"(?:Enrollment|Enrolment|Roll|Registration)"
                r"\s*(?:No\.?|Number|ID)?\s*[:\-]?\s*([A-Z0-9/-]+)",
                line,
                re.IGNORECASE,
            )

            if not enrollment_match:
                enrollment_match = re.search(
                    r"\bStudent\s+(?:ID|No\.?|Number)\b"
                    r"\s*[:\-]?\s*([A-Z0-9/-]+)",
                    line,
                    re.IGNORECASE,
                )

            if enrollment_match:
                extracted["enrollment_number"] = (
                    enrollment_match.group(1).strip().upper()
                )

    return extracted




def compare_id_card_with_registry(
    db: Session,
    student: Student,
    extracted_data: dict,
) -> dict:
    """
    Compare OCR-extracted ID information with student details
    and the simulated university registry.

    OCR corrections are used only for comparison.
    Original extracted data is preserved.
    Admin approval is always required.
    """

    extracted_name = extracted_data.get("name")
    extracted_enrollment = extracted_data.get("enrollment_number")

    if not extracted_name or not extracted_enrollment:
        return {
            "registry_match": False,
            "enrollment_match": False,
            "name_match_score": None,
            "decision": "under_review",
            "reason": "Required information could not be extracted from the ID",
        }

    extracted_enrollment = extracted_enrollment.strip().upper()
    student_enrollment = student.enrollment_number.strip().upper()

    # Conservative OCR correction: O and 0 are commonly confused.
    # Only use this for comparison, never overwrite original OCR data.
    def normalize_ocr_number(value: str) -> str:
        return value.replace("O", "0")

    normalized_extracted = normalize_ocr_number(extracted_enrollment)
    normalized_student = normalize_ocr_number(student_enrollment)

    enrollment_match = (
        extracted_enrollment == student_enrollment
        or normalized_extracted == normalized_student
    )

    if not enrollment_match:
        return {
            "registry_match": False,
            "enrollment_match": False,
            "name_match_score": None,
            "decision": "under_review",
            "reason": "OCR enrollment number does not match student profile",
        }

    # Look up the registry using the student's registered enrollment number.
    registry_record = db.scalar(
        select(StudentRegistryRecord).where(
            StudentRegistryRecord.university_id == student.university_id,
            func.upper(StudentRegistryRecord.enrollment_number) == student_enrollment,
        )
    )

    if registry_record is None:
        return {
            "registry_match": False,
            "enrollment_match": True,
            "name_match_score": None,
            "decision": "under_review",
            "reason": "No matching university registry record found",
        }

    # Compare extracted name against university registry.
    name_score = fuzz.ratio(
        extracted_name.strip().casefold(),
        registry_record.full_name.strip().casefold(),
    )

    return {
        "registry_match": True,
        "enrollment_match": True,
        "name_match_score": round(name_score, 2),
        "decision": "under_review",
        "reason": (
            "Enrollment matched after OCR character normalization; "
            "admin review required"
            if extracted_enrollment != student_enrollment
            else "Registry comparison completed; admin review required"
        ),
    }
