"use client";

import { Send, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { BriefPanel, ImageManager, ThumbnailManager, VideoManager } from "@/components/project-media";
import { ProjectForm } from "@/components/project-form";
import { StatusBadge } from "@/components/status";
import { ConfirmDialog, Empty, LoadingPage, Notice, PageHead, Panel } from "@/components/ui";
import { api, ApiError, errorText } from "@/lib/api";
import { dateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession, useTimezone } from "@/lib/session";
import type { ProjectDetail } from "@/lib/types";

const TABS = [
  ["details", "Details"],
  ["photos", "Photos"],
  ["video", "Video"],
  ["thumbnails", "Thumbnails"],
  ["brief", "Video brief"],
  ["schedules", "Schedules"],
] as const;

function ProjectView() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const params = useSearchParams();
  const tab = (params.get("tab") as (typeof TABS)[number][0]) || "details";
  const { meta } = useSession();
  const tz = useTimezone();
  const detail = useApi<ProjectDetail>(`/projects/${id}`, {
    poll: (d) => (d && [...d.videos, ...d.images, ...d.thumbnails].some((a) => a.state === "verifying" || a.state === "uploaded") ? 2500 : false),
  });
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [delError, setDelError] = useState("");
  const [saved, setSaved] = useState(false);
  const d = detail.data;
  const reload = () => void detail.reload();

  if (detail.loading && !d) return <LoadingPage label="Loading project" />;
  if (!d) {
    return detail.status === 404 ? (
      <Empty page title="Project not found" action={<Link className="btn" href="/projects">Back to projects</Link>}>
        It may have been deleted, or it belongs to another account.
      </Empty>
    ) : (
      <Notice tone="error" title="Couldn't load the project">{detail.error}</Notice>
    );
  }
  const p = d.project;
  const counts: Record<string, number> = { photos: d.images.length, video: d.videos.length, thumbnails: d.thumbnails.length, schedules: d.schedules.length };
  const readyVideo = d.videos.find((v) => v.state === "ready");

  return (
    <>
      <PageHead
        eyebrow="Project"
        title={p.name}
        actions={
          <>
            {readyVideo && (
              <Link className="btn primary" href={`/publish/new?project=${p.id}&video=${readyVideo.id}`}>
                <Send size={16} aria-hidden="true" /> Schedule
              </Link>
            )}
            <button className="btn danger" type="button" onClick={() => setConfirm(true)}>
              <Trash2 size={15} aria-hidden="true" /> Delete project
            </button>
          </>
        }
      >
        {[p.brand, p.category, p.price_text].filter(Boolean).join(" · ") || "Add a brand, category and price in Details."}
      </PageHead>
      <nav className="tabs" aria-label="Project sections">
        {TABS.map(([key, label]) => (
          <Link key={key} aria-current={tab === key ? "page" : undefined} href={`/projects/${p.id}?tab=${key}`} replace scroll={false}>
            {label}
            {counts[key] !== undefined && <span className="count">{counts[key]}</span>}
          </Link>
        ))}
      </nav>
      <div>
        {tab === "details" && (
          <Panel title="Product details" description={`Last updated ${dateTime(p.updated_at, tz)}`}>
            {saved && <div style={{ marginBottom: 12 }}><Notice tone="ok">Saved.</Notice></div>}
            <ProjectForm
              key={p.version}
              initial={p}
              submitLabel="Save changes"
              onSaved={() => {
                setSaved(true);
                reload();
              }}
            />
          </Panel>
        )}
        {tab === "photos" && meta && (
          <Panel title="Product photos" description="The first photo is the project cover. Label each angle so the brief describes it correctly.">
            <ImageManager projectId={p.id} images={d.images} angles={meta.angles} maxBytes={meta.limits.image_bytes} maxCount={meta.limits.images_per_project} onChange={reload} />
          </Panel>
        )}
        {tab === "video" && meta && (
          <Panel title="Finished videos" description="Upload the MP4 produced by your external video tool.">
            <VideoManager projectId={p.id} videos={d.videos} maxBytes={meta.limits.video_bytes} onChange={reload} />
          </Panel>
        )}
        {tab === "thumbnails" && meta && (
          <Panel title="Custom thumbnails">
            <ThumbnailManager projectId={p.id} thumbnails={d.thumbnails} maxBytes={meta.limits.thumbnail_bytes} onChange={reload} />
          </Panel>
        )}
        {tab === "brief" && (
          <Panel title="External video brief">
            <BriefPanel projectId={p.id} />
          </Panel>
        )}
        {tab === "schedules" && (
          <Panel title="Schedules for this product">
            {d.schedules.length ? (
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">Title</th>
                      <th scope="col">When ({tz})</th>
                      <th scope="col">Visibility</th>
                      <th scope="col">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.schedules.map((s) => (
                      <tr key={s.id}>
                        <td>
                          <Link href={`/queue/${s.id}`}>{s.title}</Link>
                        </td>
                        <td className="num">{dateTime(s.scheduled_at_utc, tz)}</td>
                        <td>{s.target_visibility}</td>
                        <td>
                          <StatusBadge s={s} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty title="No schedules yet">{readyVideo ? "Schedule the verified video to a connected channel." : "Upload and verify a video first."}</Empty>
            )}
          </Panel>
        )}
      </div>
      <ConfirmDialog
        open={confirm}
        title="Delete this project?"
        confirmLabel="Delete project"
        busy={busy}
        onClose={() => {
          setConfirm(false);
          setDelError("");
        }}
        onConfirm={async () => {
          setBusy(true);
          setDelError("");
          try {
            await api(`/projects/${p.id}`, { method: "DELETE" });
            router.replace("/projects");
          } catch (e) {
            setDelError(e instanceof ApiError && e.status === 409 ? "This project has active schedules. Cancel them in the queue first." : errorText(e));
          } finally {
            setBusy(false);
          }
        }}
      >
        <span>
          The project, its photos, videos and thumbnails are removed from private storage. Videos already on YouTube are not touched.
        </span>
        {delError && <span className="field-error" role="alert" style={{ display: "block", marginTop: 8 }}>{delError}</span>}
      </ConfirmDialog>
    </>
  );
}

export default function ProjectPage() {
  return (
    <Suspense fallback={<LoadingPage label="Loading project" />}>
      <ProjectView />
    </Suspense>
  );
}
