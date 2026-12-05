"use client";

import Link from "next/link";
import { PageHead, Panel } from "@/components/ui";
import { bytes } from "@/lib/format";
import { useSession } from "@/lib/session";

const STATUSES: [string, string, string][] = [
  ["Draft — not approved", "neutral", "Saved, but nothing is queued until you approve it."],
  ["Scheduled", "teal", "Approved and waiting for its time. Editable and cancellable until the worker starts."],
  ["Uploading", "teal", "The worker is sending the file with a resumable upload. Interruptions resume from the last confirmed byte."],
  ["Processing on YouTube", "teal", "Upload finished; the video is private while YouTube processes it."],
  ["Finalising", "teal", "Setting the thumbnail and preparing the release."],
  ["Release scheduled on YouTube", "teal", "The video is private on YouTube with a native publish time. YouTube releases it even if this app is offline."],
  ["Retrying soon", "amber", "A temporary problem (network, rate limit, quota). The worker retries automatically with back-off; quota waits for the daily reset (midnight Pacific)."],
  ["Needs reconnect", "amber", "Channel access was revoked or expired. Reconnect the same channel and the schedule resumes."],
  ["Needs your review", "amber", "The app stopped rather than guess — for example a lost final response, a refused thumbnail, or a missed public release window."],
  ["Cancellation pending", "amber", "The worker stops at the next safe point and confirms the result."],
  ["Uploaded privately", "ok", "Finished: YouTube confirmed the video is private."],
  ["Uploaded — unlisted", "ok", "Finished: YouTube confirmed the video is unlisted."],
  ["Published", "ok", "Finished: YouTube confirmed the video is public. This label is never shown without that confirmation."],
  ["Failed", "critical", "A permanent problem (for example rejected metadata or failed processing). Edit and retry, or remove it."],
  ["Cancelled", "neutral", "Stopped by you. Anything already uploaded stays private on YouTube."],
];

export default function HelpPage() {
  const { meta } = useSession();
  return (
    <>
      <PageHead eyebrow="Help" title="How publishing works" />
      <Panel title="From product to YouTube">
        <ol className="stack tight" style={{ margin: 0, paddingLeft: 20 }}>
          <li>
            <strong>Project.</strong> Add product details and photos from several angles in <Link href="/projects/new">a new project</Link>.
          </li>
          <li>
            <strong>External video generation.</strong> Copy the project&apos;s video brief into the tool you use. This app does not generate video and is not tied to any AI provider.
          </li>
          <li>
            <strong>Upload the MP4.</strong> It goes straight to private storage and the server verifies the container, duration, resolution and codecs before it can be scheduled.
          </li>
          <li>
            <strong>Connect YouTube.</strong> Google OAuth, one scope (<code>youtube.force-ssl</code>), tokens encrypted at rest.
          </li>
          <li>
            <strong>Schedule.</strong> Pick the time in any time zone, the visibility and the required disclosures, then approve.
          </li>
          <li>
            <strong>The worker publishes.</strong> A background process (not your browser) uploads at the time, resumes interrupted uploads, sets the thumbnail and verifies the final state with YouTube.
          </li>
        </ol>
      </Panel>
      <Panel title="Statuses" description="Each label maps to a specific, stored state. Counts on the dashboard are derived from these.">
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th scope="col">Status</th>
                <th scope="col">Meaning</th>
              </tr>
            </thead>
            <tbody>
              {STATUSES.map(([label, tone, text]) => (
                <tr key={label}>
                  <td>
                    <span className={`badge ${tone}`}>{label}</span>
                  </td>
                  <td style={{ whiteSpace: "normal" }}>{text}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      <div className="grid cols-2">
        <Panel title="Public releases and timing">
          <ul className="stack tight" style={{ margin: 0, paddingLeft: 18 }}>
            <li>Every upload starts <strong>private</strong>. Visibility changes only after processing, and the result is read back from YouTube.</li>
            <li>
              <strong>Upload at the time</strong> starts the upload at the scheduled time; a public video goes live once processing finishes.
            </li>
            <li>
              <strong>YouTube releases at the time</strong> uploads about {meta?.public_stage_lead_minutes ?? 30} minutes early and sets YouTube&apos;s own publish time, so the release is exact even if this app is offline.
            </li>
            <li>
              If the worker was offline and a public release is more than {meta?.late_grace_minutes ?? 60} minutes late, it is <strong>held for review</strong> instead of being published late. Private and unlisted uploads still go ahead.
            </li>
            <li>Daylight-saving gaps are rejected, and repeated clock times ask which occurrence you mean.</li>
          </ul>
        </Panel>
        <Panel title="YouTube rules to know">
          <ul className="stack tight" style={{ margin: 0, paddingLeft: 18 }}>
            <li>
              <strong>Made for kids</strong> must be declared for every video (COPPA). It turns off comments and personalised ads.
            </li>
            <li>
              <strong>Altered or synthetic content</strong>: disclose realistic AI-generated or altered people, places or events. YouTube adds a label.
            </li>
            <li>
              Google API projects that haven&apos;t passed YouTube&apos;s compliance audit can only upload <strong>private</strong> videos. The app reports what YouTube actually set.
            </li>
            <li>Custom thumbnails need a verified channel. If YouTube refuses one, a public release waits for your decision.</li>
            <li>The YouTube Data API has a daily quota (10,000 units by default; an upload costs about 100). Quota errors wait for the daily reset.</li>
          </ul>
        </Panel>
      </div>
      <div className="grid cols-2">
        <Panel title="Limits">
          {meta && (
            <dl className="dl">
              <dt>Video</dt>
              <dd>MP4 · up to {bytes(meta.limits.video_bytes)}</dd>
              <dt>Photo</dt>
              <dd>PNG, JPEG or WebP · up to {bytes(meta.limits.image_bytes)}</dd>
              <dt>Thumbnail</dt>
              <dd>JPEG or PNG · ≥ 640×360 · up to {bytes(meta.limits.thumbnail_bytes)}</dd>
              <dt>Photos per project</dt>
              <dd>{meta.limits.images_per_project}</dd>
              <dt>Storage per account</dt>
              <dd>{bytes(meta.limits.account_bytes)}</dd>
            </dl>
          )}
        </Panel>
        <Panel title="Privacy & data" id="privacy">
          <ul className="stack tight" style={{ margin: 0, paddingLeft: 18 }}>
            <li>Media is stored privately ({meta?.simulated ? "local demo storage" : "Cloudflare R2"}) and shown only through short-lived signed links.</li>
            <li>Google tokens are encrypted at rest, never sent to the browser, and erased when you disconnect or delete your account.</li>
            <li>Passwords are hashed with Argon2id. Sessions use HttpOnly cookies with CSRF protection.</li>
            <li>Each account can only see its own projects, media, channels and schedules.</li>
            <li>
              Delete everything from <Link href="/settings">Settings</Link>. Videos already on YouTube are managed in YouTube Studio.
            </li>
          </ul>
        </Panel>
      </div>
      {meta?.simulated && (
        <Panel title="Demo mode" flat>
          <p className="muted" style={{ margin: 0 }}>
            This server is in demo mode: a simulated YouTube replaces Google, the consent screen is local, and media stays on this machine. Simulated video IDs start with “SIM-” and never link to youtube.com. You can make the simulator misbehave on purpose (Schedule a video → Review → “Demo: simulate a problem”) to see how retries, reviews and failures are handled.
          </p>
        </Panel>
      )}
    </>
  );
}
