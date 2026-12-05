"use client";

import { Send } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { VideoPlayer } from "@/components/media";
import { VideoFacts } from "@/components/project-media";
import { StatusBadge } from "@/components/status";
import { Empty, LoadingPage, Notice, PageHead, Panel } from "@/components/ui";
import { dateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useTimezone } from "@/lib/session";
import type { Asset, Schedule } from "@/lib/types";

export default function VideoPage() {
  const { id } = useParams<{ id: string }>();
  const tz = useTimezone();
  const asset = useApi<{ asset: Asset; project_name: string | null }>(`/media/${id}`, {
    poll: (d) => (d && (d.asset.state === "verifying" || d.asset.state === "uploaded") ? 2500 : false),
  });
  const v = asset.data?.asset;
  const projectName = asset.data?.project_name;
  const schedules = useApi<{ items: Schedule[] }>(v ? `/schedules?project_id=${v.project_id}&limit=200` : null);
  if (asset.loading && !v) return <LoadingPage label="Loading video" />;
  if (!v)
    return asset.status === 404 ? (
      <Empty page title="Video not found" action={<Link className="btn" href="/media">Media library</Link>}>It may have been deleted, or it belongs to another account.</Empty>
    ) : (
      <Notice tone="error" title="Couldn't load the video">{asset.error}</Notice>
    );
  if (v.kind !== "video") return <Empty page title="This file is not a video" action={<Link className="btn" href={`/projects/${v.project_id}`}>Open project</Link>} />;
  const mine = (schedules.data?.items || []).filter((s) => s.video_id === v.id);

  return (
    <>
      <PageHead
        eyebrow="Video"
        title={v.original_filename}
        actions={
          v.state === "ready" && (
            <Link className="btn primary" href={`/publish/new?project=${v.project_id}&video=${v.id}`}>
              <Send size={16} aria-hidden="true" /> Schedule this video
            </Link>
          )
        }
      >
        From <Link href={`/projects/${v.project_id}?tab=video`}>{projectName || "its project"}</Link> · uploaded {dateTime(v.created_at, tz)}
      </PageHead>
      {v.state === "rejected" && <Notice tone="error" title="This file failed verification">{v.reject_reason}</Notice>}
      {(v.state === "verifying" || v.state === "uploaded") && <Notice tone="info">The worker is verifying this file. The page updates automatically.</Notice>}
      <div className="grid cols-main-side" style={{ alignItems: "start" }}>
        <Panel title="Preview">{v.state === "ready" ? <VideoPlayer asset={v} title={v.original_filename} /> : <p className="muted">Preview is available once the file is verified.</p>}</Panel>
        <Panel title="Verified facts" description="Read from the file on the server, not from the browser.">
          <VideoFacts v={v} />
        </Panel>
      </div>
      <Panel title="Schedules using this video">
        {mine.length ? (
          <ul className="stack tight" style={{ listStyle: "none", margin: 0, padding: 0 }}>
            {mine.map((s) => (
              <li key={s.id} className="row between">
                <Link href={`/queue/${s.id}`}>{s.title}</Link>
                <span className="row">
                  <span className="faint num">{dateTime(s.scheduled_at_utc, tz)}</span>
                  <StatusBadge s={s} />
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted" style={{ margin: 0 }}>Not scheduled yet.</p>
        )}
      </Panel>
    </>
  );
}
