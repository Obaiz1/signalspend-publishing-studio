"""Test helpers: a CSRF-aware API client, generated media fixtures and common flows."""

from __future__ import annotations

import io
import struct
import uuid
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from PIL import Image

P = "/api/publishing/v1"
PASSWORD = "correct horse battery"


# ------------------------------------------------------------------------------------- media fixtures
def png_bytes(w: int = 800, h: int = 600, color=(30, 160, 150)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def jpeg_bytes(w: int = 1280, h: int = 720, color=(200, 90, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG", quality=85)
    return buf.getvalue()


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def mp4_bytes(size: int = 700_000, *, codec: bytes = b"avc1", duration_ms: int = 5000, width: int = 1280,
              height: int = 720, with_moov: bool = True, brand: bytes = b"isom") -> bytes:
    """Structurally valid ISO-BMFF file (ftyp + moov with video/audio traks + mdat), padded to ``size``."""
    ftyp = _box(b"ftyp", brand + struct.pack(">I", 512) + b"isomiso2avc1mp41")
    mvhd = _box(b"mvhd", b"\x00\x00\x00\x00" + struct.pack(">IIII", 0, 0, 1000, duration_ms) + b"\x00" * 80)

    def trak(handler: bytes, fourcc: bytes, w: int, h: int) -> bytes:
        tkhd = _box(b"tkhd", b"\x00\x00\x00\x07" + struct.pack(">IIIII", 0, 0, 1, 0, duration_ms) + b"\x00" * 8
                    + b"\x00" * 8 + b"\x00" * 36 + struct.pack(">II", w << 16, h << 16))
        hdlr = _box(b"hdlr", b"\x00" * 4 + b"\x00" * 4 + handler + b"\x00" * 12 + b"Handler\x00")
        stsd = _box(b"stsd", b"\x00" * 4 + struct.pack(">I", 1) + struct.pack(">I", 86) + fourcc + b"\x00" * 78)
        minf = _box(b"minf", _box(b"stbl", stsd))
        return _box(b"trak", tkhd + _box(b"mdia", hdlr + minf))

    moov = _box(b"moov", mvhd + trak(b"vide", codec, width, height) + trak(b"soun", b"mp4a", 0, 0))
    head = ftyp + (moov if with_moov else b"")
    pad = max(0, size - len(head) - 8)
    pattern = bytes((i * 7) % 251 for i in range(4096))
    return head + struct.pack(">I4s", 8 + pad, b"mdat") + (pattern * (pad // 4096 + 1))[:pad]


# ------------------------------------------------------------------------------------------ API client
class Api:
    def __init__(self, client: TestClient):
        self.c = client
        self.csrf = ""
        self.user: dict[str, Any] | None = None

    def refresh_csrf(self) -> str:
        r = self.c.get(f"{P}/auth/csrf")
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf_token"]
        return self.csrf

    def _h(self, extra: dict | None = None) -> dict:
        if not self.csrf:
            self.refresh_csrf()
        return {"X-CSRF-Token": self.csrf, **(extra or {})}

    def get(self, path: str, **kw):
        return self.c.get(P + path, **kw)

    def post(self, path: str, json: Any = None, headers: dict | None = None, **kw):
        return self.c.post(P + path, json=json, headers=self._h(headers), **kw)

    def patch(self, path: str, json: Any = None, **kw):
        return self.c.patch(P + path, json=json, headers=self._h(), **kw)

    def delete(self, path: str, json: Any = None, **kw):
        return self.c.request("DELETE", P + path, json=json, headers=self._h(), **kw)

    # ----------------------------------------------------------------------------------------- flows
    def register(self, email: str, password: str = PASSWORD, name: str = "Test User", tz: str = "Asia/Karachi"):
        self.refresh_csrf()
        r = self.post("/auth/register", {"email": email, "password": password, "display_name": name,
                                         "timezone": tz})
        assert r.status_code == 201, r.text
        self.csrf = r.json()["csrf_token"]
        self.user = r.json()["user"]
        return r

    def login(self, email: str, password: str = PASSWORD):
        self.refresh_csrf()
        r = self.post("/auth/login", {"email": email, "password": password})
        if r.status_code == 200:
            self.csrf = r.json()["csrf_token"]
            self.user = r.json()["user"]
        return r

    def project(self, name: str = "Aurora Desk Lamp", **extra) -> dict:
        body = {"name": name, "brand": "Lumen", "category": "Home", "description": "A warm, dimmable lamp.",
                "features": ["USB-C", "3 colour temperatures"], "keywords": ["lamp", "desk"], **extra}
        r = self.post("/projects", body)
        assert r.status_code == 201, r.text
        return r.json()

    def init_upload(self, project_id: str, kind: str, data: bytes, mime: str, angle: str | None = None,
                    filename: str | None = None):
        return self.post("/media/uploads/init", {
            "project_id": project_id, "kind": kind, "filename": filename or f"file.{mime.split('/')[1]}",
            "mime": mime, "size": len(data), "angle": angle,
        })

    def put_blob(self, upload: dict, data: bytes):
        return self.c.put(upload["url"], content=data, headers=upload["headers"])

    def upload(self, project_id: str, kind: str, data: bytes, mime: str, angle: str | None = None,
               *, put_data: bytes | None = None) -> Any:
        r = self.init_upload(project_id, kind, data, mime, angle)
        assert r.status_code == 201, r.text
        body = r.json()
        put = self.put_blob(body["upload"], put_data if put_data is not None else data)
        assert put.status_code == 200, put.text
        return self.post(f"/media/uploads/{body['asset']['id']}/complete")

    def connect_demo_channel(self, key: str = "product-lab") -> dict:
        r = self.post("/channels/youtube/connect")
        assert r.status_code == 200, r.text
        state = parse_qs(urlparse(r.json()["authorization_url"]).query)["state"][0]
        cb = self.c.get(f"{P}/channels/youtube/callback", params={"state": state, "code": f"sim-code.{key}.abc"},
                        follow_redirects=False)
        assert cb.status_code == 303, cb.text
        assert "result=connected" in cb.headers["location"], cb.headers["location"]
        channels = self.get("/channels").json()["items"]
        return next(c for c in channels if c["channel_id"] == f"SIM-CH-{key}")

    def schedule_body(self, project_id: str, video_id: str, connection_id: str, **over) -> dict:
        body = {
            "project_id": project_id, "video_id": video_id, "connection_id": connection_id,
            "title": "Aurora lamp — launch", "description": "Meet the Aurora desk lamp.", "tags": ["lamp", "desk"],
            "category_id": "26", "made_for_kids": False, "contains_synthetic_media": False,
            "target_visibility": "private", "release_strategy": "upload_at_time",
            "local_time": "2026-12-05T15:00", "timezone": "Asia/Karachi", "approve": True, "confirm_rights": True,
        }
        body.update(over)
        return body

    def create_schedule(self, body: dict, key: str | None = None):
        return self.post("/schedules", body, headers={"Idempotency-Key": key or f"k-{uuid.uuid4().hex}"})


def ready_video(api: Api, project_id: str, ctx, size: int = 700_000) -> dict:
    """Upload a video and run the verify job inline (what the worker does)."""
    from publishing_studio.worker.engine import Worker

    r = api.upload(project_id, "video", mp4_bytes(size), "video/mp4")
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "verifying"
    Worker(ctx, "verify-helper").run_once(limit=5)
    asset = api.get(f"/media/{r.json()['id']}").json()["asset"]
    assert asset["state"] == "ready", asset
    return asset


def new_key() -> str:
    return f"k-{uuid.uuid4().hex}"
