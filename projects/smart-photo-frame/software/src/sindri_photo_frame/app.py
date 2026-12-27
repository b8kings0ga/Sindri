from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import signal
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path

from aiohttp import web

from .buttons import GPIOButtonAdapter
from .render import DisplayLoop
from .store import InvalidPhoto, PhotoStore, StorageQuotaExceeded


LOG = logging.getLogger("sindri-photo-frame")
COOKIE_NAME = "frame_session"
MAX_UPLOAD_BYTES = 25 * 1024**2


INDEX_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sindri 相框</title><style>
:root{color-scheme:dark;font-family:ui-sans-serif,system-ui;background:#151713;color:#eee8dc}body{max-width:760px;margin:0 auto;padding:28px 18px 80px}h1{font:500 34px Georgia,serif;margin:0 0 8px}.muted{color:#a9a69d}.card{border:1px solid #3d4038;border-radius:18px;padding:18px;margin-top:18px;background:#1d201b}input,select,button{font:inherit;border-radius:10px;border:1px solid #555b4e;padding:10px 12px;background:#262a23;color:#eee8dc}button{cursor:pointer;background:#a97842;border-color:#a97842;color:#fff}ul{padding:0;list-style:none}li{display:flex;gap:10px;justify-content:space-between;border-top:1px solid #35382f;padding:12px 0}code{color:#dcb57f}</style></head>
<body><h1>Sindri 相框</h1><p class="muted">仅限家庭局域网 · 原图保存在相框本地</p>
<section class="card" id="pair"><h2>配对</h2><input id="code" inputmode="numeric" maxlength="6" placeholder="屏幕上的六位码"><button onclick="pair()">连接</button></section>
<section class="card"><h2>上传照片</h2><input id="photo" type="file" accept="image/jpeg,image/png,image/webp" multiple><button onclick="upload()">上传</button><p id="status" class="muted"></p></section>
<section class="card"><h2>播放设置</h2><label>间隔 <input id="interval" type="number" min="15" max="300" value="15"> 秒</label> <label>方向 <select id="rotation"><option>0</option><option>90</option><option>180</option><option>270</option></select></label> <button onclick="saveSettings()">保存</button></section>
<section class="card"><h2>照片</h2><ul id="photos"></ul></section>
<script>
async function api(path,options={}){const r=await fetch(path,options);if(!r.ok)throw new Error((await r.json().catch(()=>({error:r.statusText}))).error);return r.status===204?null:r.json()}
async function pair(){await api('/api/v1/pair',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({code:document.querySelector('#code').value})});document.querySelector('#pair').hidden=true;await refresh()}
async function upload(){for(const file of document.querySelector('#photo').files){const form=new FormData();form.append('photo',file);await api('/api/v1/photos',{method:'POST',body:form})}document.querySelector('#status').textContent='上传完成';await refresh()}
async function removePhoto(id){await api('/api/v1/photos/'+id,{method:'DELETE'});await refresh()}
async function saveSettings(){await api('/api/v1/settings',{method:'PATCH',headers:{'content-type':'application/json'},body:JSON.stringify({interval_seconds:Number(document.querySelector('#interval').value),rotation:Number(document.querySelector('#rotation').value),fit:'contain'})});await refresh()}
async function refresh(){try{const p=await api('/api/v1/photos');const s=await api('/api/v1/settings');document.querySelector('#pair').hidden=true;document.querySelector('#interval').value=s.interval_seconds;document.querySelector('#rotation').value=s.rotation;document.querySelector('#photos').innerHTML=p.photos.map(x=>`<li><span>${x.original_name} <small>${x.width}×${x.height}</small></span><button onclick="removePhoto('${x.id}')">删除</button></li>`).join('')}catch(e){document.querySelector('#pair').hidden=false}}refresh();
</script></body></html>"""


class PairingGate:
    def __init__(self):
        self.code = f"{secrets.randbelow(1_000_000):06d}"
        self.salt = secrets.token_bytes(16)
        self.digest = hashlib.pbkdf2_hmac("sha256", self.code.encode(), self.salt, 120_000)

    def verify(self, code: str) -> bool:
        candidate = hashlib.pbkdf2_hmac("sha256", code.encode(), self.salt, 120_000)
        return hmac.compare_digest(self.digest, candidate)


class RuntimeState:
    def __init__(self, store: PhotoStore, display: DisplayLoop | None = None):
        self.store = store
        self.pairing = PairingGate()
        self.display = display

    def button_action(self, action: str) -> None:
        if action == "next" and self.display:
            self.display.next_photo()
        elif action == "rotate":
            settings = self.store.get_settings()
            self.store.update_settings(rotation=(int(settings["rotation"]) + 90) % 360)
        elif action == "shutdown":
            subprocess.run(
                ["busctl", "call", "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "PowerOff", "b", "false"],
                check=False,
            )


STATE_KEY = web.AppKey("state", RuntimeState)


def require_auth(request: web.Request) -> None:
    state = request.app[STATE_KEY]
    if not state.store.authenticate(request.cookies.get(COOKIE_NAME)):
        raise web.HTTPUnauthorized(text=json.dumps({"error": "pairing required"}), content_type="application/json")


async def index(_request: web.Request) -> web.Response:
    return web.Response(text=INDEX_HTML, content_type="text/html")


async def health(request: web.Request) -> web.Response:
    state = request.app[STATE_KEY]
    return web.json_response({"status": "ok", "photos": len(state.store.list_photos()), "used_bytes": state.store.used_bytes()})


async def pair(request: web.Request) -> web.Response:
    state = request.app[STATE_KEY]
    try:
        payload = await request.json()
    except (json.JSONDecodeError, web.HTTPBadRequest):
        raise web.HTTPBadRequest(text=json.dumps({"error": "invalid JSON"}), content_type="application/json")
    if not state.pairing.verify(str(payload.get("code", ""))):
        raise web.HTTPUnauthorized(text=json.dumps({"error": "invalid pairing code"}), content_type="application/json")
    token = state.store.create_session()
    response = web.json_response({"status": "paired"})
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="Strict", max_age=30 * 24 * 3600, path="/")
    return response


async def list_photos(request: web.Request) -> web.Response:
    require_auth(request)
    state = request.app[STATE_KEY]
    return web.json_response({"photos": [asdict(photo) for photo in state.store.list_photos()]})


async def upload_photo(request: web.Request) -> web.Response:
    require_auth(request)
    state = request.app[STATE_KEY]
    reader = await request.multipart()
    field = await reader.next()
    if field is None or field.name != "photo" or not field.filename:
        raise web.HTTPBadRequest(text=json.dumps({"error": "multipart field 'photo' is required"}), content_type="application/json")
    descriptor, temporary_name = tempfile.mkstemp(prefix="upload-", suffix=".tmp", dir=state.store.incoming_dir)
    temporary = Path(temporary_name)
    size = 0
    try:
        with open(descriptor, "wb", closefd=True) as handle:
            while chunk := await field.read_chunk(64 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise web.HTTPRequestEntityTooLarge(max_size=MAX_UPLOAD_BYTES, actual_size=size)
                handle.write(chunk)
            handle.flush()
        photo, created = state.store.add_temp_file(temporary, field.filename)
        return web.json_response({"photo": asdict(photo), "created": created}, status=201 if created else 200)
    except InvalidPhoto as error:
        raise web.HTTPUnsupportedMediaType(text=json.dumps({"error": str(error)}), content_type="application/json")
    except StorageQuotaExceeded as error:
        raise web.HTTPInsufficientStorage(text=json.dumps({"error": str(error)}), content_type="application/json")
    finally:
        temporary.unlink(missing_ok=True)


async def delete_photo(request: web.Request) -> web.Response:
    require_auth(request)
    state = request.app[STATE_KEY]
    if not state.store.delete_photo(request.match_info["photo_id"]):
        raise web.HTTPNotFound(text=json.dumps({"error": "photo not found"}), content_type="application/json")
    return web.Response(status=204)


async def get_settings(request: web.Request) -> web.Response:
    require_auth(request)
    return web.json_response(request.app[STATE_KEY].store.get_settings())


async def patch_settings(request: web.Request) -> web.Response:
    require_auth(request)
    try:
        payload = await request.json()
        settings = request.app[STATE_KEY].store.update_settings(
            interval_seconds=payload.get("interval_seconds"),
            rotation=payload.get("rotation"),
            fit=payload.get("fit"),
        )
    except (json.JSONDecodeError, TypeError, ValueError) as error:
        raise web.HTTPBadRequest(text=json.dumps({"error": str(error)}), content_type="application/json")
    return web.json_response(settings)


def create_app(store: PhotoStore, pairing: PairingGate | None = None) -> web.Application:
    app = web.Application(client_max_size=MAX_UPLOAD_BYTES + 1024**2)
    state = RuntimeState(store)
    if pairing is not None:
        state.pairing = pairing
    app[STATE_KEY] = state
    app.add_routes([
        web.get("/", index),
        web.get("/healthz", health),
        web.post("/api/v1/pair", pair),
        web.get("/api/v1/photos", list_photos),
        web.post("/api/v1/photos", upload_photo),
        web.delete("/api/v1/photos/{photo_id:[0-9a-f]{64}}", delete_photo),
        web.get("/api/v1/settings", get_settings),
        web.patch("/api/v1/settings", patch_settings),
    ])
    return app


async def serve(args: argparse.Namespace) -> None:
    store = PhotoStore(args.data_dir, args.quota_gb * 1024**3)
    pairing = PairingGate()
    display = DisplayLoop(store, pairing.code) if args.display else None
    app = create_app(store, pairing)
    state = app[STATE_KEY]
    state.display = display
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, args.host, args.port)
    await site.start()
    LOG.warning("pairing code: %s", pairing.code)
    tasks: list[asyncio.Task] = []
    if display:
        tasks.append(asyncio.create_task(display.run()))
    gpio = None
    if args.gpio_pin is not None:
        gpio = GPIOButtonAdapter(args.gpio_pin, state.button_action, asyncio.get_running_loop())
        tasks.append(asyncio.create_task(gpio.run()))
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stopped.set)
        except NotImplementedError:
            pass
    await stopped.wait()
    if display:
        display.running = False
    if gpio:
        gpio.close()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await runner.cleanup()


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Sindri local-first smart photo frame")
    value.add_argument("--data-dir", type=Path, default=Path("/var/lib/sindri-photo-frame"))
    value.add_argument("--quota-gb", type=int, default=24)
    value.add_argument("--host", default="0.0.0.0")
    value.add_argument("--port", type=int, default=8787)
    value.add_argument("--display", action="store_true")
    value.add_argument("--gpio-pin", type=int)
    return value


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(serve(parser().parse_args()))


if __name__ == "__main__":
    main()
