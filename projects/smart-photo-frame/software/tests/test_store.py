from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from sindri_photo_frame.render import compose_frame
from sindri_photo_frame.store import InvalidPhoto, PhotoStore, StorageQuotaExceeded


def image_bytes(size=(640, 480), image_format="JPEG") -> bytes:
    output = BytesIO()
    Image.new("RGB", size, (90, 120, 150)).save(output, image_format)
    return output.getvalue()


def temporary_upload(store: PhotoStore, payload: bytes) -> Path:
    target = store.incoming_dir / "test-upload.tmp"
    target.write_bytes(payload)
    return target


def test_add_deduplicate_render_rotate_and_delete(tmp_path):
    store = PhotoStore(tmp_path / "data", quota_bytes=10_000_000)
    first, created = store.add_temp_file(temporary_upload(store, image_bytes()), "../holiday.jpg")
    assert created is True
    assert first.original_name == "holiday.jpg"
    duplicate, created = store.add_temp_file(temporary_upload(store, image_bytes()), "copy.jpg")
    assert created is False
    assert duplicate.id == first.id
    rendered = compose_frame(store.photo_path(first), (1280, 800), rotation=90)
    assert rendered.size == (1280, 800)
    assert store.delete_photo(first.id) is True
    assert store.list_photos() == []


def test_invalid_image_and_quota_are_rejected(tmp_path):
    store = PhotoStore(tmp_path / "data", quota_bytes=10)
    with pytest.raises(StorageQuotaExceeded):
        store.add_temp_file(temporary_upload(store, image_bytes()), "photo.jpg")
    roomy = PhotoStore(tmp_path / "roomy", quota_bytes=1000)
    with pytest.raises(InvalidPhoto):
        roomy.add_temp_file(temporary_upload(roomy, b"not-an-image"), "bad.jpg")


def test_settings_validation_and_hashed_sessions(tmp_path):
    store = PhotoStore(tmp_path / "data")
    assert store.update_settings(interval_seconds=30, rotation=90, fit="cover")["rotation"] == 90
    with pytest.raises(ValueError):
        store.update_settings(interval_seconds=1)
    token = store.create_session()
    assert store.authenticate(token)
    assert not store.authenticate("wrong")
    assert token not in store.db_path.read_bytes().decode("latin1")
