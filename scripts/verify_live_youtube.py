"""OPT-IN, owner-only live verification: ONE private upload to a real YouTube channel through the full app path.

This drives the running LIVE-mode stack exactly like a user would (upload to R2, schedule, worker uploads with the
resumable YouTube API, readback). The video is always PRIVATE and synthetic (the generated sample MP4). Nothing is
ever made public by this script. Delete the test video in YouTube Studio afterwards if you want.

It refuses to run unless ALL of these hold:
  * the server reports mode=live and real_uploads_enabled=true (P4_MODE=live, P4_ALLOW_REAL_UPLOADS=true)
  * you sign in as the channel owner and pick an already-connected channel
  * you type the exact confirmation sentence shown (no flag can skip this)

This consumes one call from the project's videos.insert quota (a dedicated bucket, documented on 2026-12-05 as
100 calls/day per project; read the real value in Google Cloud Console > APIs & Services > Quotas).
Until this has been run by the owner, YouTube publishing is reported as:
BLOCKED — live integration not verified.

Usage (from the repository root):  python scripts/verify_live_youtube.py [--base http://localhost:3004] --email you@yourdomain
"""

from __future__ import annotations

import argparse
import getpass
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from studio_client import ApiError, Studio  # noqa: E402

SAMPLE = Path(__file__).resolve().parent / ".sample-media" / "product-demo.mp4"
TERMINAL = {"completed", "failed", "cancelled", "needs_review", "needs_reconnect"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://localhost:3004")
    ap.add_argument("--email", required=True)
    ap.add_argument("--timezone", default="Asia/Karachi")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not sys.stdin.isatty():
        print("Refusing: this check needs an interactive terminal for the owner's confirmation.")
        return 2
    if not SAMPLE.exists():
        print("Sample video missing. Run: python scripts/make_sample_media.py")
        return 2

    s = Studio(args.base)
    meta = s.meta()
    if meta.get("mode") != "live" or meta.get("simulated"):
        print("BLOCKED — live integration not verified: the server is not in live mode (P4_MODE=live).")
        return 2
    if not meta.get("real_uploads_enabled"):
        print("BLOCKED — live integration not verified: the server has P4_ALLOW_REAL_UPLOADS=false.")
        return 2

    s.sign_in(args.email, getpass.getpass(f"Password for {args.email}: "))
    channels = [c for c in s.get("/channels")["items"] if c["status"] == "active" and c["mode"] == "live"]
    if not channels:
        print("No connected live channel. Connect one in the app first (YouTube channels > Connect).")
        return 2
    for i, c in enumerate(channels, 1):
        print(f"  {i}. {c['channel_title']} ({c.get('channel_handle') or c['channel_id']})")
    pick = input("Channel number for ONE private test upload: ").strip()
    if not pick.isdigit() or not 1 <= int(pick) <= len(channels):
        print("No channel chosen. Nothing was uploaded.")
        return 3
    ch = channels[int(pick) - 1]
    sentence = f"UPLOAD ONE PRIVATE TEST VIDEO TO {ch['channel_title']}"
    print(f'\nThis will upload "{SAMPLE.name}" ({SAMPLE.stat().st_size:,} bytes) as a PRIVATE video to that channel.')
    if input(f'Type exactly:  {sentence}\n> ').strip() != sentence:
        print("Not confirmed. Nothing was uploaded.")
        return 3

    project = s.post("/projects", {"name": "Live verification (private test)", "description":
                                   "Created by scripts/verify_live_youtube.py. Safe to delete."})
    video = s.wait_ready(s.upload(project["id"], "video", SAMPLE)["id"], timeout=300)
    if video["state"] != "ready":
        print(f"The video did not verify: {video['state']} {video.get('reject_reason') or ''}")
        return 1
    when = (datetime.now(ZoneInfo(args.timezone)) + timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M")
    try:
        sched = s.schedule({
            "project_id": project["id"], "video_id": video["id"], "connection_id": ch["id"],
            "title": "Publishing Studio live verification (private)", "description": "Automated private test upload.",
            "tags": ["test"], "category_id": "28", "made_for_kids": False, "contains_synthetic_media": False,
            "target_visibility": "private", "local_time": when, "timezone": args.timezone,
            "approve": True, "confirm_rights": True,
        })
    except ApiError as e:
        print(f"Scheduling failed: {e}")
        return 1
    print(f"Scheduled for {when} {args.timezone}. The worker uploads it; you may close the browser.")
    deadline = time.monotonic() + 30 * 60
    state = sched["state"]
    while state not in TERMINAL and time.monotonic() < deadline:
        time.sleep(10)
        sched = s.get(f"/schedules/{sched['id']}")
        if sched["state"] != state:
            state = sched["state"]
            print(f"  {time.strftime('%H:%M:%S')}  {sched['status_label']}")
    print(f"\nResult: {sched['status_label']} (state={state})")
    if sched.get("provider_video_id"):
        print(f"YouTube video id: {sched['provider_video_id']}")
    if sched.get("youtube_url"):
        print(f"Link (private, visible only to the channel owner): {sched['youtube_url']}")
    print("Record this outcome in docs/TEST_EVIDENCE.md. Delete the private test video in YouTube Studio if you wish.")
    return 0 if state == "completed" else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (EOFError, KeyboardInterrupt):
        # Windows reports NUL as a terminal, so a closed stdin can get past the isatty() check.
        print("Cancelled: no confirmation was typed. Nothing was uploaded.")
        sys.exit(2)
