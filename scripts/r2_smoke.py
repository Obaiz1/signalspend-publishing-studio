"""OPT-IN live check of the private Cloudflare R2 bucket. Never runs by accident.

It writes ONE tiny synthetic object under smoke/, proves a presigned PUT and GET work with the same adapter the
app uses, checks the object is NOT publicly readable without a signature, then deletes it.

Requirements (all of them):
  * P4_R2_ACCOUNT_ID (or P4_R2_ENDPOINT), P4_R2_ACCESS_KEY_ID, P4_R2_SECRET_ACCESS_KEY, P4_R2_BUCKET in the environment
  * the bucket owner's approval to write a test object
  * typing the bucket name when asked (or --yes-i-own-this-bucket <name> for unattended use by the owner)

Run from the repository root:   backend/.venv/Scripts/python scripts/r2_smoke.py      (Windows)
                       backend/.venv/bin/python scripts/r2_smoke.py          (macOS/Linux)
Until this has been run with real credentials, R2 is reported as: BLOCKED — live integration not verified.
"""

from __future__ import annotations

import argparse
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "src"))

from publishing_studio.config import Settings  # noqa: E402
from publishing_studio.media.storage import R2Storage  # noqa: E402


def http(method: str, url: str, data: bytes | None = None, headers: dict | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes-i-own-this-bucket", metavar="BUCKET", default=None)
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    s = Settings()
    if not s.r2_configured:
        print("BLOCKED — live integration not verified: P4_R2_* credentials are not set.")
        return 2
    print(f"Endpoint: {s.r2_endpoint_url}\nBucket:   {s.r2_bucket}")
    print("This writes one ~40-byte object under smoke/ and deletes it straight after.")
    confirm = args.yes_i_own_this_bucket or input(f"Type the bucket name ({s.r2_bucket}) to continue: ").strip()
    if confirm != s.r2_bucket:
        print("Not confirmed. Nothing was written.")
        return 3

    store = R2Storage(endpoint_url=s.r2_endpoint_url, access_key=s.r2_access_key_id,
                      secret_key=s.r2_secret_access_key, bucket=s.r2_bucket, region=s.r2_region)
    key = f"smoke/{time.strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(4)}.txt"
    body = f"publishing-studio r2 smoke {secrets.token_hex(8)}\n".encode()
    ok = True
    try:
        put = store.presign_put(key, "text/plain", len(body), 300)
        status, _ = http(put.method, put.url, body, put.headers)
        print(f"  {'PASS' if status in (200, 201) else 'FAIL'}  presigned PUT ({status})")
        ok &= status in (200, 201)
        info = store.head(key)
        print(f"  {'PASS' if info and info.size == len(body) else 'FAIL'}  HEAD sees {info.size if info else 0} bytes")
        ok &= bool(info and info.size == len(body))
        get = store.presign_get(key, 120, "text/plain")
        status, got = http("GET", get.url)
        print(f"  {'PASS' if got == body else 'FAIL'}  presigned GET returns the same bytes ({status})")
        ok &= got == body
        unsigned = get.url.split("?", 1)[0]
        status, _ = http("GET", unsigned)
        refused = status in (400, 401, 403, 404)
        print(f"  {'PASS' if refused else 'FAIL'}  unsigned GET refused ({status}): bucket is private")
        ok &= refused
    finally:
        try:
            store.delete(key)
            print(f"  PASS  test object deleted ({key})")
        except Exception as exc:  # report, never hide, a failed cleanup
            ok = False
            print(f"  FAIL  could not delete {key}: {exc} — delete it manually")
    print("R2 live check:", "VERIFIED" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (EOFError, KeyboardInterrupt):
        # Windows reports NUL as a terminal, so a closed stdin can get past the isatty() check.
        print("Cancelled: no confirmation was typed. Nothing was uploaded.")
        sys.exit(2)
