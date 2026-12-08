from io import BytesIO
from pathlib import Path
import shutil
from uuid import uuid4

import pytest
from PIL import Image

from app.core.config import settings
from app.services.id_card_storage import (
    DocumentTooLargeError,
    DocumentValidationError,
    document_path,
    store_document,
)


def image_bytes(image_format="PNG"):
    image = Image.new("RGB", (32, 24), color=(20, 80, 120))
    output = BytesIO()
    image.save(output, format=image_format)
    return output.getvalue()


@pytest.fixture
def upload_test_dir():
    directory = Path(__file__).parent / f".upload-test-{uuid4().hex}"
    directory.mkdir()
    try:
        yield directory
    finally:
        # This is the uniquely named temporary directory created above.
        shutil.rmtree(directory)


def test_store_reencodes_supported_images_without_client_filename(monkeypatch, upload_test_dir):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(upload_test_dir / "private"))

    key, media_type = store_document(image_bytes("PNG"))

    path = document_path(key)
    assert path.parent == upload_test_dir / "private"
    assert path.is_file()
    assert path.name == key and "/" not in key and "\\" not in key
    assert media_type == "image/png"
    with Image.open(path) as normalized:
        assert normalized.format == "PNG"
        assert normalized.size == (32, 24)


def test_rejects_mime_spoof_and_truncated_image(monkeypatch, upload_test_dir):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(upload_test_dir / "private"))

    with pytest.raises(DocumentValidationError):
        store_document(b"<html>not an image</html>")
    with pytest.raises(DocumentValidationError):
        store_document(image_bytes("PNG")[:20])


def test_rejects_over_limit_image(monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 1)
    with pytest.raises(DocumentTooLargeError):
        store_document(b"x" * (1024 * 1024 + 1))


def test_rejects_image_pixel_bomb(monkeypatch):
    monkeypatch.setattr(settings, "ID_CARD_MAX_PIXELS", 100)
    with pytest.raises(DocumentValidationError):
        store_document(image_bytes("PNG"))


def test_document_path_rejects_traversal():
    with pytest.raises(ValueError):
        document_path("../outside.png")
