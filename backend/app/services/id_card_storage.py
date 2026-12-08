"""Private, normalized image storage for student verification documents."""
from io import BytesIO
import os
from pathlib import Path
import secrets
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import settings

_FORMAT_DETAILS = {
    "JPEG": (".jpg", "image/jpeg"),
    "PNG": (".png", "image/png"),
}


class DocumentValidationError(ValueError):
    """The provided document is not an accepted image or exceeds limits."""


class DocumentTooLargeError(DocumentValidationError):
    """The upload exceeds the configured maximum size."""


def _allowed_formats() -> set[str]:
    formats = {part.strip().upper() for part in settings.ID_CARD_ALLOWED_FORMATS.split(",") if part.strip()}
    return formats & _FORMAT_DETAILS.keys()


def _private_root() -> Path:
    root = Path(settings.UPLOAD_DIR).expanduser().resolve()
    # This service never mounts the directory as static content. Keep files private
    # on disk as well; newly created directories/files have owner-only permissions.
    root.mkdir(parents=True, exist_ok=True, mode=0o700 if os.name != "nt" else 0o777)
    if os.name != "nt":
        root.chmod(0o700)
    return root


def store_document(contents: bytes) -> tuple[str, str]:
    """Validate and re-encode an image, returning (opaque storage key, media type)."""
    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if not contents:
        raise DocumentValidationError("The uploaded file is empty")
    if len(contents) > max_bytes:
        raise DocumentTooLargeError("The uploaded file exceeds the configured size limit")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            source = Image.open(BytesIO(contents))
            actual_format = (source.format or "").upper()
            if actual_format not in _allowed_formats():
                raise DocumentValidationError("Upload a PNG or JPEG image")
            source.verify()

            image = Image.open(BytesIO(contents))
            width, height = image.size
            if width <= 0 or height <= 0 or width * height > settings.ID_CARD_MAX_PIXELS:
                raise DocumentValidationError("The image dimensions exceed the configured limit")
            image.load()
            image = ImageOps.exif_transpose(image)

            extension, media_type = _FORMAT_DETAILS[actual_format]
            output = BytesIO()
            if actual_format == "JPEG":
                image.convert("RGB").save(output, format="JPEG", quality=92, optimize=True)
            else:
                mode = "RGBA" if "A" in image.getbands() else "RGB"
                image.convert(mode).save(output, format="PNG", optimize=True)
    except DocumentValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise DocumentValidationError("The uploaded file is not a valid supported image") from exc

    file_key = f"{secrets.token_hex(24)}{extension}"
    path = _private_root() / file_key
    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600 if os.name != "nt" else 0o666,
    )
    try:
        with os.fdopen(descriptor, "wb") as destination:
            destination.write(output.getvalue())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return file_key, media_type


def document_path(file_key: str) -> Path:
    """Resolve an opaque key without allowing traversal outside the private root."""
    if not file_key or Path(file_key).name != file_key or file_key in (".", ".."):
        raise ValueError("Invalid document storage key")
    root = _private_root()
    path = (root / file_key).resolve()
    if path.parent != root:
        raise ValueError("Invalid document storage key")
    return path


def delete_document(file_key: str) -> None:
    try:
        document_path(file_key).unlink(missing_ok=True)
    except ValueError:
        # Never let a corrupt DB key turn cleanup into arbitrary file deletion.
        return
