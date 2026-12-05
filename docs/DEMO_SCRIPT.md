# Demo script (about 8 minutes, demo mode)

Everything runs locally with a **simulated** YouTube channel. Say so at the start: nothing is uploaded to
YouTube, results carry the SIMULATED badge and `SIM-` IDs, and there are no youtube.com links.

## Before the audience arrives (5 minutes)

```bash
cd project4
python scripts/dev.py db && python scripts/dev.py migrate
# shorter simulated processing and faster polling make the demo snappier:
#   PowerShell: $env:P4_WORKER_POLL_SECONDS="2"; $env:P4_SIM_PROCESSING_SECONDS="8"
#   bash:       export P4_WORKER_POLL_SECONDS=2 P4_SIM_PROCESSING_SECONDS=8
python scripts/dev.py up                                   # API, worker, web
python scripts/seed_demo.py --email demo@example.com       # note the printed password
```

Have ready: a product photo or two and a short MP4 (H.264/AAC), or the generated samples in
`scripts/.sample-media/` (created by `python scripts/make_sample_media.py`). Open <http://localhost:3004>
(not 127.0.0.1).

## 1. The problem (30 s)

"A seller makes a product video with an external tool and wants it on their YouTube channel at a set time, without
keeping a laptop open. This studio stores the product, the photos and the video privately, connects the seller's
own channel, and a background worker uploads at the chosen time."

## 2. Sign in and look around (1 min)

Sign in as `demo@example.com`. On the **dashboard**: counts by status, success rate *with its denominator*, the
next 7 days, the worker pill ("Worker online"), storage used. Point out the SIMULATED banner.

## 3. A product with photos from several angles (1.5 min)

Open **Aurora Desk Lamp**: details, seven photos labelled by angle, reorder by drag or buttons. Upload one more
photo: it is checked on the server (real image, size, type) before it appears.

## 4. External video handoff (1 min)

**Brief** tab → *Generate the brief*: product facts plus the list of reference photos, ready to paste into any
video tool. Show the uploaded MP4: verified facts (resolution, codecs, duration) and the player.

## 5. Channel connection (45 s)

**YouTube channels**: the connected demo channel, its scope (`youtube.force-ssl`), "Verify" and the disconnect
impact preview. Mention that in live mode this is Google's real consent screen, with PKCE and a single-use state,
and that the refresh token is stored encrypted.

## 6. Schedule an upload two minutes ahead (1.5 min)

**Schedule a video** → choose the video → channel, *private*, date today, time 2–3 minutes ahead (the wizard
shows the upload time in Asia/Karachi and refuses times less than 2 minutes away) → title, description, tags,
category, made-for-kids answer, altered/synthetic-content answer → confirm rights → **Schedule upload**.

Show the queue detail: "Scheduled", the exact UTC instant, the timeline.

## 7. Close the browser (the key moment) (1.5 min)

Close the browser window completely. Optionally stop the worker for a moment to show the dashboard's
"Worker not responding" pill, then start it again — the due job waits in the database and runs on restart.

Reopen the browser after the time has passed: the schedule shows **Uploaded privately** with a `SIM-…` video ID,
and the timeline shows upload started → uploaded → processed → completed. The dashboard's "Successful" count
went up.

## 8. Honest statuses and failure handling (45 s)

Open the seeded schedule that used the `network_drop` fault: the timeline has "Upload resumed from the confirmed
offset" — the upload continued instead of starting over. Open **Help & statuses**: "Published" appears only
after YouTube confirms public visibility.

## 9. Close (30 s)

"Live mode is implemented — Google OAuth, YouTube resumable upload, Cloudflare R2 — but it is **not verified
against the real services yet**: that needs the owner's Google Cloud project, an R2 bucket and an explicit go-ahead
for one private test upload (DEPLOYMENT.md)."

## If something goes wrong

| Symptom | Fix |
|---|---|
| "Origin refused" or sign-in loops | Use `http://localhost:3004`, not `127.0.0.1` |
| Worker pill says "not responding" | The worker process stopped; restart `dev.py up` |
| Upload stays "Scheduled" after its time | Check the worker terminal; the job runs when the worker is back |
| Port 3004/8004/5434 busy | Stop the other process or container (`docker stop p4-postgres-dev`) |
