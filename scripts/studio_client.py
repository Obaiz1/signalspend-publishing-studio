"""Small standard-library client for the Publishing Studio API, shared by the operator scripts.

It behaves like the browser: an opaque session cookie, the CSRF header on every mutating request and the
public origin in the Origin header. No third-party packages are needed.
"""

from __future__ import annotations

import http.cookiejar
import json
import mimetypes
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

PREFIX = "/api/publishing/v1"


class ApiError(RuntimeError):
    def __init__(self, status: int, payload: Any):
        self.status, self.payload = status, payload
        msg = payload.get("message") if isinstance(payload, dict) else str(payload)[:200]
        code = payload.get("code") if isinstance(payload, dict) else ""
        fields = payload.get("field_errors") if isinstance(payload, dict) else None
        super().__init__(f"HTTP {status} {code}: {msg}" + (f" {fields}" if fields else ""))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # the OAuth callback redirects to the UI; we only need its cookie
        return None


class Studio:
    def __init__(self, base: str = "http://localhost:3004"):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect())
        self.csrf: str | None = None

    # -- transport ---------------------------------------------------------------------------------------
    def call(self, method: str, path: str, body: Any = None, *, raw: bytes | None = None,
             headers: dict[str, str] | None = None, ok: tuple[int, ...] = (200, 201, 202, 204)) -> Any:
        url = path if path.startswith("http") else f"{self.base}{PREFIX}{path}"
        h = {"Accept": "application/json", "Origin": self.base, "User-Agent": "publishing-studio-scripts/0.1"}
        data = raw
        if raw is None and body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if method not in ("GET", "HEAD") and self.csrf:
            h["X-CSRF-Token"] = self.csrf
        h.update(headers or {})
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with self.opener.open(req, timeout=120) as r:
                status, payload = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, payload = e.code, e.read()
        try:
            parsed: Any = json.loads(payload) if payload else None
        except ValueError:
            parsed = payload.decode(errors="replace")
        if status not in ok:
            raise ApiError(status, parsed)
        if isinstance(parsed, dict) and isinstance(parsed.get("csrf_token"), str):
            self.csrf = parsed["csrf_token"]
        return parsed

    def get(self, path: str, **kw: Any) -> Any:
        return self.call("GET", path, **kw)

    def post(self, path: str, body: Any = None, **kw: Any) -> Any:
        return self.call("POST", path, body, **kw)

    # -- flows -------------------------------------------------------------------------------------------
    def meta(self) -> dict:
        return self.get("/meta")

    def sign_in(self, email: str, password: str, name: str = "Demo Seller", timezone: str = "Asia/Karachi",
                create: bool = False) -> dict:
        self.get("/auth/csrf")
        if create:
            try:
                return self.post("/auth/register", {"email": email, "password": password, "display_name": name,
                                                    "timezone": timezone})
            except ApiError as e:
                if e.status not in (400, 409, 422):
                    raise
                self.get("/auth/csrf")
        return self.post("/auth/login", {"email": email, "password": password})

    def upload(self, project_id: str, kind: str, file: Path, angle: str | None = None,
               label: str | None = None) -> dict:
        data = file.read_bytes()
        mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        init = self.post("/media/uploads/init", {"project_id": project_id, "kind": kind, "filename": file.name,
                                                 "mime": mime, "size": len(data), "angle": angle, "label": label or ""})
        up = init["upload"]
        part = up.get("part_size")
        if part and len(data) > part:  # the host takes large files in parts (one request per part)
            for start in range(0, len(data), part):
                end = min(len(data), start + part) - 1
                self.call("PUT", up["url"], raw=data[start:end + 1],
                          headers={**(up.get("headers") or {}), "Content-Range": f"bytes {start}-{end}/{len(data)}"})
        else:
            self.call(up.get("method", "PUT"), up["url"], raw=data, headers=up.get("headers") or {})
        return self.post(f"/media/uploads/{init['asset']['id']}/complete")

    def wait_ready(self, asset_id: str, timeout: float = 120) -> dict:
        end = time.monotonic() + timeout
        while True:
            a = self.get(f"/media/{asset_id}")["asset"]
            if a["state"] in ("ready", "rejected") or time.monotonic() > end:
                return a
            time.sleep(1.5)

    def connect_demo_channel(self, key: str = "product-lab") -> dict:
        start = self.post("/channels/youtube/connect")
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(start["authorization_url"]).query)["state"][0]
        code = f"sim-code.{key}.{uuid.uuid4().hex[:8]}"
        self.call("GET", f"/channels/youtube/callback?state={state}&code={code}", ok=(200, 302, 303, 307))
        return self.get("/channels")

    def schedule(self, body: dict) -> dict:
        return self.post("/schedules", body, headers={"Idempotency-Key": str(uuid.uuid4())})

