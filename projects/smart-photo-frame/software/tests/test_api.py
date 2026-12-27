from io import BytesIO

from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from sindri_photo_frame.app import PairingGate, create_app
from sindri_photo_frame.store import PhotoStore


def jpeg() -> bytes:
    output = BytesIO()
    Image.new("RGB", (320, 240), (180, 130, 80)).save(output, "JPEG")
    return output.getvalue()


async def test_pair_upload_settings_delete_and_health(tmp_path):
    store = PhotoStore(tmp_path / "data")
    pairing = PairingGate()
    async with TestClient(TestServer(create_app(store, pairing))) as client:
        health = await client.get("/healthz")
        assert health.status == 200
        denied = await client.get("/api/v1/photos")
        assert denied.status == 401
        bad_pair = await client.post("/api/v1/pair", json={"code": "000000" if pairing.code != "000000" else "999999"})
        assert bad_pair.status == 401
        paired = await client.post("/api/v1/pair", json={"code": pairing.code})
        assert paired.status == 200
        assert paired.cookies["frame_session"]["httponly"]

        form = FormData()
        form.add_field("photo", jpeg(), filename="family.jpg", content_type="image/jpeg")
        uploaded = await client.post("/api/v1/photos", data=form)
        assert uploaded.status == 201
        photo = (await uploaded.json())["photo"]

        listed = await client.get("/api/v1/photos")
        assert len((await listed.json())["photos"]) == 1
        changed = await client.patch("/api/v1/settings", json={"interval_seconds": 30, "rotation": 90, "fit": "contain"})
        assert (await changed.json())["rotation"] == 90
        removed = await client.delete(f"/api/v1/photos/{photo['id']}")
        assert removed.status == 204


async def test_upload_rejects_corrupt_payload(tmp_path):
    store = PhotoStore(tmp_path / "data")
    pairing = PairingGate()
    async with TestClient(TestServer(create_app(store, pairing))) as client:
        await client.post("/api/v1/pair", json={"code": pairing.code})
        form = FormData()
        form.add_field("photo", b"broken", filename="broken.jpg", content_type="image/jpeg")
        response = await client.post("/api/v1/photos", data=form)
        assert response.status == 415


async def test_upload_rejects_more_than_25mb(tmp_path):
    store = PhotoStore(tmp_path / "data", quota_bytes=100 * 1024**2)
    pairing = PairingGate()
    async with TestClient(TestServer(create_app(store, pairing))) as client:
        await client.post("/api/v1/pair", json={"code": pairing.code})
        form = FormData()
        form.add_field("photo", b"x" * (25 * 1024**2 + 1), filename="too-large.jpg", content_type="image/jpeg")
        response = await client.post("/api/v1/photos", data=form)
        assert response.status == 413
        assert list(store.incoming_dir.iterdir()) == []
