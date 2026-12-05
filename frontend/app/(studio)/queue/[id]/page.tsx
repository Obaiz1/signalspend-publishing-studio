"use client";

import { CheckCircle2, ExternalLink, Pencil, RefreshCw, RotateCcw, Trash2, XCircle } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { ScheduleEditor } from "@/components/schedule-edit";
import { SimBadge, StatusBadge } from "@/components/status";
import { ConfirmDialog, Dialog, Empty, LoadingPage, Notice, PageHead, Panel, Progress } from "@/components/ui";
import { api, ApiError, errorText } from "@/lib/api";
import { bytes, dateTime, eventLabel, relative, STRATEGY_LABEL, VISIBILITY_LABEL } from "@/lib/format";
import { useApi, useNow } from "@/lib/hooks";
import { useSession, useTimezone } from "@/lib/session";
import type { ActivityItem, Attempt, Schedule } from "@/lib/types";

const ACTIVE = new Set(["uploading", "processing", "ready_remote", "cancel_requested", "armed", "retry_wait", "scheduled"]);
const TERMINAL = new Set(["completed", "cancelled", "failed"]);

function cancelText(s: Schedule): string {
  if (s.state === "draft" || (s.state === "scheduled" && s.job?.state !== "running")) return "Nothing has been sent to YouTube yet, so the schedule is cancelled straight away.";
  if (s.state === "armed") return "The release scheduled on YouTube is removed (the video goes back to private with no publish time), and the change is read back to confirm it.";
  if (["uploading", "processing", "ready_remote", "scheduled"].includes(s.state))
    return "The worker stops at the next safe point. If part of the video already reached YouTube it stays private there — nothing is made public.";
  return "The schedule stops here. Anything already uploaded stays private on YouTube.";
}

function eventTone(type: string): string {
  if (/completed|processed|uploaded|thumbnail_set|remote_change_applied|connected/.test(type)) return "ok";
  if (/failed/.test(type)) return "critical";
  if (/review|retry|reconnect|cancel|thumbnail_failed/.test(type)) return "warn";
  return "info";
}

function Detail() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const tz = useTimezone();
  const now = useNow(15_000);
  const { meta } = useSession();
  const sched = useApi<Schedule>(`/schedules/${id}`, { poll: (d) => (d && !TERMINAL.has(d.state) ? (ACTIVE.has(d.state) && d.state !== "scheduled" ? 2500 : 8000) : false) });
  const events = useApi<{ events: ActivityItem[]; attempts: Attempt[] }>(`/schedules/${id}/events`, { poll: (d) => (sched.data && !TERMINAL.has(sched.data.state) ? 5000 : d ? false : 0) });
  const [edit, setEdit] = useState<"local" | "remote" | null>(null);
  const [dialog, setDialog] = useState<"cancel" | "delete" | "approve" | "retry_now" | "retry_new" | "link" | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "error" | "info" | "warn"; text: string } | null>(null);
  const [rights, setRights] = useState(false);
  const [pub, setPub] = useState(false);
  const [videoId, setVideoId] = useState("");
  const s = sched.data;

  async function act(fn: () => Promise<Schedule | void>, ok?: string) {
    setBusy(true);
    setMsg(null);
    try {
      const r = await fn();
      if (r) sched.setData(r);
      setDialog(null);
      if (ok) setMsg({ tone: "ok", text: ok });
      void events.reload();
      void sched.reload();
    } catch (e) {
      if (e instanceof ApiError && e.code === "confirm_publish_now_required") setDialog("retry_now");
      else if (e instanceof ApiError && e.code === "confirm_new_upload_required") setDialog("retry_new");
      else {
        setMsg({ tone: "error", text: errorText(e) });
        setDialog(null);
      }
    } finally {
      setBusy(false);
    }
  }

  if (sched.loading && !s) return <LoadingPage label="Loading schedule" />;
  if (!s)
    return sched.status === 404 ? (
      <Empty page title="Schedule not found" action={<Link className="btn" href="/queue">Back to the queue</Link>}>
        It may have been removed, or it belongs to another account.
      </Empty>
    ) : (
      <Notice tone="error" title="Couldn't load the schedule">{sched.error}</Notice>
    );

  const has = (a: string) => s.actions.includes(a);
  const pct = s.progress && s.progress.total_bytes ? s.progress.confirmed_bytes / s.progress.total_bytes : 0;
  const live = s.mode === "live";

  return (
    <>
      <PageHead
        eyebrow="Schedule"
        title={s.title}
        actions={
          <>
            {has("approve") && (
              <button className="btn primary" type="button" onClick={() => setDialog("approve")}>
                <CheckCircle2 size={15} aria-hidden="true" /> Approve
              </button>
            )}
            {has("edit") && (
              <button className="btn" type="button" onClick={() => setEdit("local")}>
                <Pencil size={15} aria-hidden="true" /> Edit
              </button>
            )}
            {has("edit_remote") && (
              <button className="btn" type="button" onClick={() => setEdit("remote")}>
                <Pencil size={15} aria-hidden="true" /> Edit on YouTube
              </button>
            )}
            {has("retry") && (
              <button className="btn" type="button" disabled={busy} onClick={() => act(() => api<Schedule>(`/schedules/${s.id}/retry`, { method: "POST", body: {} }), "Retry queued.")}>
                <RotateCcw size={15} aria-hidden="true" /> Retry
              </button>
            )}
            {has("cancel") && (
              <button className="btn danger" type="button" onClick={() => setDialog("cancel")}>
                <XCircle size={15} aria-hidden="true" /> Cancel
              </button>
            )}
            {has("delete") && (
              <button className="btn ghost" type="button" onClick={() => setDialog("delete")}>
                <Trash2 size={15} aria-hidden="true" /> Remove
              </button>
            )}
          </>
        }
      >
        <span className="row" style={{ gap: 8 }}>
          <StatusBadge s={s} />
          {s.simulated && <SimBadge />}
          <span>
            {s.project_name} → {s.channel_title}
          </span>
        </span>
      </PageHead>

      {params.get("created") && (
        <Notice tone="ok" title={s.state === "draft" ? "Saved as a draft" : "Scheduled"}>
          {s.state === "draft"
            ? "Approve it when you're ready — nothing is queued until then."
            : `The worker will start at ${dateTime(s.upload_after_utc, tz)}. You can close the browser.`}
        </Notice>
      )}
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      {s.review_message && (
        <Notice tone="warn" title="Needs your decision">
          {s.review_message}
          <div className="btn-row" style={{ marginTop: 10 }}>
            {has("accept_default_thumbnail") && (
              <button className="btn sm primary" type="button" disabled={busy} onClick={() => act(() => api<Schedule>(`/schedules/${s.id}/accept-default-thumbnail`, { method: "POST" }), "YouTube's default thumbnail accepted; the release continues.")}>
                Use YouTube&apos;s default thumbnail
              </button>
            )}
            {has("replace_thumbnail") && (
              <Link className="btn sm" href={`/projects/${s.project_id}?tab=thumbnails`}>
                Upload a different thumbnail
              </Link>
            )}
            {s.review_reason === "ambiguous_upload" && (
              <button className="btn sm" type="button" onClick={() => setDialog("link")}>
                I found it in YouTube Studio — link the video ID
              </button>
            )}
            {has("reconcile") && (
              <button className="btn sm" type="button" disabled={busy} onClick={() => act(() => api<Schedule>(`/schedules/${s.id}/reconcile`, { method: "POST", body: {} }), "Checked against YouTube.")}>
                <RefreshCw size={14} aria-hidden="true" /> Check YouTube now
              </button>
            )}
          </div>
        </Notice>
      )}
      {s.state === "needs_reconnect" && (
        <Notice tone="warn" title="Paused: the channel needs reconnecting">
          Access to {s.channel_title} was revoked or expired. <Link href="/channels">Reconnect the channel</Link> — this schedule resumes automatically.
        </Notice>
      )}
      {s.pending_changes && (
        <Notice tone="info" title="Change waiting for YouTube's confirmation">
          {Object.keys(s.pending_changes).join(", ")} will update once YouTube confirms it.
        </Notice>
      )}
      {s.last_error_message && s.state !== "needs_review" && (
        <Notice tone={s.state === "failed" ? "error" : s.state === "cancelled" || s.state === "completed" ? "info" : "warn"}>
          {s.last_error_message}
          {s.last_error_code && <span className="faint mono"> ({s.last_error_code})</span>}
        </Notice>
      )}
      {s.state === "uploading" && (
        <Panel title="Upload progress">
          <Progress value={pct} indeterminate={!s.progress} label="Upload progress" />
          <p className="faint num" style={{ margin: "8px 0 0" }}>
            {s.progress ? `${bytes(s.progress.confirmed_bytes)} of ${bytes(s.progress.total_bytes)} confirmed by YouTube (${Math.round(pct * 100)}%)` : "Starting the resumable upload…"}
          </p>
        </Panel>
      )}

      <div className="grid cols-main-side" style={{ alignItems: "start" }}>
        <Panel title="Details">
          <dl className="review-list">
            <dt>Scheduled for</dt>
            <dd>
              {dateTime(s.scheduled_at_utc, s.timezone)} <span className="faint">({s.timezone})</span>
              <div className="faint">
                {dateTime(s.scheduled_at_utc, "UTC")}
                {s.timezone !== tz && ` · ${dateTime(s.scheduled_at_utc, tz)} your time`} · {relative(s.scheduled_at_utc, now)}
              </div>
            </dd>
            {s.upload_after_utc !== s.scheduled_at_utc && (
              <>
                <dt>Upload starts</dt>
                <dd>{dateTime(s.upload_after_utc, tz)}</dd>
              </>
            )}
            <dt>Visibility</dt>
            <dd>
              {VISIBILITY_LABEL[s.target_visibility]}
              {s.target_visibility === "public" && <span className="faint"> · {STRATEGY_LABEL[s.release_strategy]}</span>}
            </dd>
            <dt>Video</dt>
            <dd>
              <Link href={`/videos/${s.video_id}`}>{s.video_filename || "Open video"}</Link>
            </dd>
            <dt>Thumbnail</dt>
            <dd>{s.thumbnail_id ? `Custom (${s.thumbnail_status.replace(/_/g, " ")})` : "YouTube default"}</dd>
            <dt>Category</dt>
            <dd>{meta?.categories[s.category_id] || s.category_id}</dd>
            <dt>Tags</dt>
            <dd>{s.tags.join(", ") || "—"}</dd>
            <dt>Made for kids</dt>
            <dd>{s.made_for_kids ? "Yes" : "No"}</dd>
            <dt>Altered/synthetic content</dt>
            <dd>{s.contains_synthetic_media ? "Yes (disclosed)" : "No"}</dd>
            <dt>Description</dt>
            <dd style={{ whiteSpace: "pre-wrap" }}>{s.description || "—"}</dd>
          </dl>
        </Panel>
        <div className="grid">
          <Panel title="On YouTube" description={s.simulated ? "Simulated channel — nothing is on youtube.com." : "What YouTube last reported."}>
            <dl className="dl">
              <dt>Video ID</dt>
              <dd className="mono">{s.provider_video_id || "Not uploaded yet"}</dd>
              <dt>Visibility</dt>
              <dd>{s.observed.privacy ? VISIBILITY_LABEL[s.observed.privacy] || s.observed.privacy : "—"}</dd>
              <dt>Release time</dt>
              <dd>{s.observed.publish_at ? dateTime(s.observed.publish_at, tz) : "—"}</dd>
              <dt>Processing</dt>
              <dd>{s.observed.processing_status || s.observed.upload_status || "—"}</dd>
              <dt>Last checked</dt>
              <dd>{s.observed.at ? relative(s.observed.at, now) : "—"}</dd>
            </dl>
            {live && s.provider_video_id && (
              <div className="btn-row" style={{ marginTop: 12 }}>
                {s.youtube_url && s.observed.privacy !== "private" && (
                  <a className="btn sm" href={s.youtube_url} target="_blank" rel="noopener noreferrer">
                    <ExternalLink size={14} aria-hidden="true" /> Watch on YouTube
                  </a>
                )}
                <a className="btn sm" href={`https://studio.youtube.com/video/${encodeURIComponent(s.provider_video_id)}/edit`} target="_blank" rel="noopener noreferrer">
                  <ExternalLink size={14} aria-hidden="true" /> Open in YouTube Studio
                </a>
              </div>
            )}
            {s.simulated && s.provider_video_id && <p className="faint" style={{ margin: "10px 0 0" }}>Simulated IDs start with “SIM-” and never link to youtube.com.</p>}
          </Panel>
          <Panel title="Worker">
            <dl className="dl">
              <dt>Stage</dt>
              <dd>{s.job ? s.job.stage.replace(/_/g, " ") : "Not queued"}</dd>
              <dt>Job state</dt>
              <dd>{s.job?.state || "—"}</dd>
              <dt>Attempts</dt>
              <dd className="num">{s.job?.attempts ?? 0}</dd>
              {s.job?.run_after && !TERMINAL.has(s.state) && (
                <>
                  <dt>Next run</dt>
                  <dd>
                    {dateTime(s.job.run_after, tz)} <span className="faint">({relative(s.job.run_after, now)})</span>
                  </dd>
                </>
              )}
            </dl>
          </Panel>
        </div>
      </div>

      <Panel title="Timeline" description="Everything that happened to this schedule, newest last.">
        {events.data?.events.length ? (
          <ol className="timeline">
            {events.data.events.map((e) => (
              <li key={e.id}>
                <span className={`tl-dot ${eventTone(e.type)}`} aria-hidden="true" />
                <div>
                  <strong>{eventLabel(e.type)}</strong>
                  <div className="faint num">{dateTime(e.at, tz, { second: "2-digit" })}</div>
                  {typeof e.details.message === "string" && <div className="muted" style={{ fontSize: 13.5 }}>{e.details.message}</div>}
                  {typeof e.details.reason === "string" && <div className="muted" style={{ fontSize: 13.5 }}>{e.details.reason}</div>}
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <p className="muted" style={{ margin: 0 }}>No events yet.</p>
        )}
        {!!events.data?.attempts.length && (
          <details className="disclose" style={{ marginTop: 10 }}>
            <summary>Worker attempts ({events.data.attempts.length})</summary>
            <div className="table-wrap" style={{ marginTop: 10 }}>
              <table className="data">
                <thead>
                  <tr>
                    <th scope="col">Stage</th>
                    <th scope="col">Started</th>
                    <th scope="col">Outcome</th>
                    <th scope="col">HTTP</th>
                    <th scope="col">Detail</th>
                  </tr>
                </thead>
                <tbody>
                  {events.data.attempts.map((a) => (
                    <tr key={a.id}>
                      <td>{a.stage}</td>
                      <td className="num">{dateTime(a.started_at, tz, { second: "2-digit" })}</td>
                      <td>{a.outcome || "running"}</td>
                      <td className="num">{a.http_status ?? "—"}</td>
                      <td style={{ whiteSpace: "normal" }}>{[a.reason_code, a.reason].filter(Boolean).join(" · ") || (a.bytes_confirmed ? `${bytes(a.bytes_confirmed)} confirmed` : "—")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </Panel>

      <Dialog open={!!edit} wide title={edit === "remote" ? "Edit the scheduled release" : "Edit schedule"} onClose={() => setEdit(null)}>
        {edit && (
          <ScheduleEditor
            key={`${s.id}-${s.version}-${edit}`}
            s={s}
            remote={edit === "remote"}
            onCancel={() => setEdit(null)}
            onSaved={(n) => {
              sched.setData(n);
              setEdit(null);
              setMsg({ tone: "ok", text: edit === "remote" ? "Change sent. It shows as applied once YouTube confirms it." : "Saved." });
              void events.reload();
            }}
          />
        )}
      </Dialog>
      <ConfirmDialog open={dialog === "cancel"} title="Cancel this schedule?" confirmLabel="Cancel schedule" busy={busy} onClose={() => setDialog(null)} onConfirm={() => act(() => api<Schedule>(`/schedules/${s.id}/cancel`, { method: "POST" }))}>
        {cancelText(s)}
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog === "delete"}
        title="Remove from the queue?"
        confirmLabel="Remove"
        busy={busy}
        onClose={() => setDialog(null)}
        onConfirm={async () => {
          setBusy(true);
          try {
            await api(`/schedules/${s.id}`, { method: "DELETE" });
            router.replace("/queue");
          } catch (e) {
            setMsg({ tone: "error", text: errorText(e) });
            setDialog(null);
          } finally {
            setBusy(false);
          }
        }}
      >
        The schedule disappears from your queue and calendar. {s.provider_video_id ? "The video on YouTube is not deleted — manage it in YouTube Studio." : "Nothing was uploaded."}
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog === "approve"}
        title="Approve for publishing?"
        confirmLabel="Approve and queue"
        danger={false}
        busy={busy}
        confirmDisabled={!rights || (s.target_visibility === "public" && !pub)}
        onClose={() => setDialog(null)}
        onConfirm={() => act(() => api<Schedule>(`/schedules/${s.id}/approve`, { method: "POST", body: { version: s.version, confirm_rights: rights, confirm_public: pub } }), "Approved. The worker will run it at the scheduled time.")}
      >
        <label className="check">
          <input type="checkbox" checked={rights} onChange={(e) => setRights(e.target.checked)} /> I own or have permission to use everything in this video, and the details are accurate.
        </label>
        {s.target_visibility === "public" && (
          <label className="check" style={{ marginTop: 8 }}>
            <input type="checkbox" checked={pub} onChange={(e) => setPub(e.target.checked)} /> I want this video to become public at the scheduled time.
          </label>
        )}
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog === "retry_now"}
        title="Publish now?"
        confirmLabel="Yes, publish now"
        danger={false}
        busy={busy}
        onClose={() => setDialog(null)}
        onConfirm={() => act(() => api<Schedule>(`/schedules/${s.id}/retry`, { method: "POST", body: { confirm_publish_now: true } }), "Queued to publish now.")}
      >
        The original release time has passed. Publishing now makes the video visible later than planned. To pick a new time instead, close this and use Edit.
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog === "retry_new"}
        title="Upload again as a new video?"
        confirmLabel="Upload a new copy"
        busy={busy}
        onClose={() => setDialog(null)}
        onConfirm={() => act(() => api<Schedule>(`/schedules/${s.id}/retry`, { method: "POST", body: { confirm_new_upload: true } }), "A new upload was queued.")}
      >
        The earlier upload may already exist on the channel. Check YouTube Studio first: if it is there, link its ID instead. Uploading again can create a duplicate.
      </ConfirmDialog>
      <Dialog
        open={dialog === "link"}
        title="Link the video you found"
        onClose={() => setDialog(null)}
        footer={
          <>
            <button className="btn ghost" type="button" onClick={() => setDialog(null)}>
              Close
            </button>
            <button className="btn primary" type="button" disabled={busy || !videoId.trim()} onClick={() => act(() => api<Schedule>(`/schedules/${s.id}/reconcile`, { method: "POST", body: { video_id: videoId.trim() } }), "Linked. The worker continues from the existing upload.")}>
              Link video
            </button>
          </>
        }
      >
        <p className="muted" style={{ margin: 0 }}>Open YouTube Studio for {s.channel_title}, find the upload titled “{s.title}”, and paste its video ID. The app checks it on the channel before continuing — it never re-uploads.</p>
        <label className="field" htmlFor="vid">
          Video ID
          <input id="vid" className="input mono" value={videoId} onChange={(e) => setVideoId(e.target.value)} placeholder={s.simulated ? "SIM-…" : "11-character ID"} />
        </label>
      </Dialog>
    </>
  );
}

export default function ScheduleDetailPage() {
  return (
    <Suspense fallback={<LoadingPage label="Loading schedule" />}>
      <Detail />
    </Suspense>
  );
}
