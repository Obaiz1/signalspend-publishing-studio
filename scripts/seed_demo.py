"""Seed a DEMO-mode studio with a realistic account, through the public API only.

Creates (or signs in to) a demo user, one product project with seven angle photos, a custom thumbnail and a
verified MP4, connects the simulated channel and adds four schedules that show every main state:

  1. private upload a few minutes from now   -> the worker uploads it while you watch (or with the browser closed)
  2. unlisted upload tomorrow at 18:00
  3. public release in three days (YouTube releases it at the time; uploaded early as private)
  4. private upload in ten minutes with a simulated network drop -> resumes from the confirmed offset

Refuses to run against a live-mode server. Needs the sample media:  python scripts/make_sample_media.py

Usage:
  python scripts/seed_demo.py [--base http://localhost:3004] [--email demo@example.com] [--password ...]
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from studio_client import ApiError, Studio  # noqa: E402

MEDIA = Path(__file__).resolve().parent / ".sample-media"
ANGLES = [("front", "front.png"), ("back", "back.png"), ("left", "left.png"), ("right", "right.png"),
          ("top", "top.png"), ("detail", "detail.png"), ("in-use", "in-use.jpg")]
TZ = "Asia/Karachi"


def local(dt: datetime) -> str:
    return dt.astimezone(ZoneInfo(TZ)).strftime("%Y-%m-%dT%H:%M")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default=os.environ.get("P4_BASE_URL", "http://localhost:3004"))
    ap.add_argument("--email", default="demo@example.com")
    ap.add_argument("--password", default=os.environ.get("P4_DEMO_PASSWORD"))
    ap.add_argument("--name", default="Demo Seller")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to a legacy code page

    missing = [n for _, n in ANGLES if not (MEDIA / n).exists()] + [
        n for n in ("thumbnail.jpg", "product-demo.mp4") if not (MEDIA / n).exists()]
    if missing:
        print(f"Sample media missing ({', '.join(missing)}). Run: python scripts/make_sample_media.py", file=sys.stderr)
        return 2

    s = Studio(args.base)
    meta = s.meta()
    if not meta.get("simulated"):
        print("Refusing to seed: this server is in LIVE mode. Seeding is for demo mode only.", file=sys.stderr)
        return 3
    password = args.password or ("demo-" + secrets.token_urlsafe(12))
    try:
        s.sign_in(args.email, password, args.name, TZ, create=True)
    except ApiError as e:
        print(f"Could not register or sign in as {args.email}: {e}", file=sys.stderr)
        if not args.password:
            print("If this account already exists, pass its --password (or P4_DEMO_PASSWORD).", file=sys.stderr)
        return 4

    project = s.post("/projects", {
        "name": "Aurora Desk Lamp", "brand": "Lumen", "category": "Home office", "price_text": "PKR 7,999",
        "description": "A warm, dimmable desk lamp with three colour temperatures and USB-C power.",
        "features": ["Three colour temperatures", "USB-C powered", "Touch dimmer", "Folds flat for travel"],
        "target_audience": "Students and home-office workers",
        "keywords": ["desk lamp", "home office", "led", "usb-c"],
    })
    pid = project["id"]
    for angle, name in ANGLES:
        s.upload(pid, "image", MEDIA / name, angle=angle)
    thumb = s.upload(pid, "thumbnail", MEDIA / "thumbnail.jpg")
    video = s.wait_ready(s.upload(pid, "video", MEDIA / "product-demo.mp4")["id"])
    if video["state"] != "ready":
        print(f"The video did not verify ({video['state']}: {video.get('reject_reason')}). Is the worker running?",
              file=sys.stderr)
        return 5

    channels = s.connect_demo_channel("product-lab")["items"]
    cid = next(c["id"] for c in channels if c["status"] == "active")

    now = datetime.now(ZoneInfo(TZ))
    tomorrow = (now + timedelta(days=1)).replace(hour=18, minute=0, second=0, microsecond=0)
    in3 = (now + timedelta(days=3)).replace(hour=18, minute=0, second=0, microsecond=0)
    common = {"project_id": pid, "video_id": video["id"], "connection_id": cid, "category_id": "26",
              "made_for_kids": False, "contains_synthetic_media": False, "timezone": TZ, "approve": True,
              "confirm_rights": True, "tags": ["desk lamp", "home office", "aurora"],
              "description": "Meet Aurora: three colour temperatures, a touch dimmer and USB-C power."}
    plans = [
        dict(title="Aurora Desk Lamp — 30-second tour", target_visibility="private",
             local_time=local(now + timedelta(minutes=3)), thumbnail_id=thumb["id"]),
        dict(title="Aurora Desk Lamp — unboxing", target_visibility="unlisted", local_time=local(tomorrow),
             confirm_repeat=True),
        dict(title="Aurora Desk Lamp — launch day", target_visibility="public", release_strategy="publish_at_time",
             confirm_public=True, local_time=local(in3), confirm_repeat=True, thumbnail_id=thumb["id"]),
        dict(title="Aurora Desk Lamp — resilience demo", target_visibility="private",
             local_time=local(now + timedelta(minutes=10)), confirm_repeat=True, demo_fault="network_drop"),
    ]
    created = []
    for p in plans:
        try:
            created.append(s.schedule({**common, **p}))
        except ApiError as e:
            print(f"  skipped '{p['title']}': {e}", file=sys.stderr)

    print(f"Demo account : {args.email}" + ("" if args.password else f"  (password: {password})"))
    print(f"Project      : {project['name']}  {args.base}/projects/{pid}")
    print(f"Media        : {len(ANGLES)} photos, 1 thumbnail, 1 verified MP4")
    print(f"Channel      : {channels[0]['channel_title']}")
    for c in created:
        print(f"Schedule     : {c['status_label']:<24} {c['title']}  ->  {args.base}/queue/{c['id']}")
    print("Everything above is simulated: nothing was sent to YouTube or Cloudflare R2.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
