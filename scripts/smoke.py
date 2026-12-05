"""Fast end-to-end smoke check against a running stack (demo or live). Creates a throwaway account, never uploads.

Checks: liveness/readiness (database, migrations, storage, worker heartbeat), the public meta endpoint, the
security headers on the web front end, registration + session + CSRF refusal, an image upload round trip
(demo mode only, so live R2 is never touched), account deletion, and that demo mode never shows youtube.com links.

Usage:  python scripts/smoke.py [--base http://localhost:3004]
Exit code 0 = all checks passed; the failing check is printed otherwise.
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from studio_client import ApiError, Studio  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(ok: bool, label: str) -> bool:
    RESULTS.append((ok, label))
    print(f"  {'PASS' if ok else 'FAIL'}  {label}")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default=os.environ.get("P4_BASE_URL", "http://localhost:3004"))
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to a legacy code page
    s = Studio(args.base)
    print(f"Smoke test against {args.base}")

    live = s.get("/health/live")
    check(live.get("status") == "ok", "API is live")
    ready = s.get("/health/ready", ok=(200, 503))
    checks = ready.get("checks", {})
    check(checks.get("database") == "ok", f"database reachable ({checks.get('database')})")
    check(bool(checks.get("migrations")), f"migrations applied (head {checks.get('migrations')})")
    check(checks.get("worker") == "online", f"worker heartbeat ({checks.get('worker')})")
    meta = s.meta()
    demo = bool(meta.get("simulated"))
    check(meta.get("mode") in ("demo", "live"), f"mode reported: {meta.get('mode')}")

    with urllib.request.urlopen(args.base + "/", timeout=30) as r:
        headers = {k.lower(): v for k, v in r.headers.items()}
    check("frame-ancestors 'none'" in headers.get("content-security-policy", ""), "web: CSP with frame-ancestors")
    check(headers.get("x-content-type-options") == "nosniff", "web: nosniff header")

    email = f"smoke-{secrets.token_hex(4)}@example.com"
    password = "smoke-" + secrets.token_urlsafe(14)
    s.sign_in(email, password, "Smoke Test", create=True)
    me = s.get("/auth/me")
    check(me["user"]["email"] == email, "register + session cookie")
    token, s.csrf = s.csrf, "forged"
    try:
        s.post("/projects", {"name": "should fail"})
        check(False, "forged CSRF token refused")
    except ApiError as e:
        check(e.status == 403, "forged CSRF token refused")
    s.csrf = token

    project = s.post("/projects", {"name": "Smoke project"})
    if demo:
        sample = Path(__file__).resolve().parent / ".sample-media" / "front.png"
        if sample.exists():
            img = s.upload(project["id"], "image", sample, angle="front")
            check(img["state"] == "ready", "image upload verified (local demo storage)")
            prev = s.get(f"/media/{img['id']}/preview")
            check("url" in prev, "signed preview URL issued")
        else:
            print("  SKIP  image upload (run scripts/make_sample_media.py first)")
        dash = s.get("/dashboard")
        check("youtube.com" not in str(dash), "demo dashboard contains no youtube.com links")
    else:
        print("  SKIP  uploads in live mode (smoke never writes to R2; use scripts/r2_smoke.py with approval)")

    s.call("DELETE", f"/projects/{project['id']}")
    s.call("DELETE", "/auth/account", {"password": password, "confirm": "DELETE MY ACCOUNT"})
    try:
        s.get("/auth/me")
        check(False, "account deleted and session ended")
    except ApiError as e:
        check(e.status == 401, "account deleted and session ended")

    failed = [label for ok, label in RESULTS if not ok]
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
