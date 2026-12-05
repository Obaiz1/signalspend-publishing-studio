"use client";

import Link from "next/link";
import { useState } from "react";
import { AssetThumb, KindIcon } from "@/components/media";
import { angleLabel } from "@/components/project-media";
import { Empty, LoadingPage, Notice, PageHead, Panel, Progress, Segmented } from "@/components/ui";
import { bytes, duration } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { Asset, AssetKind, Project, Usage } from "@/lib/types";

type Filter = "all" | AssetKind;
type Row = Asset & { project_name?: string };

export default function MediaLibraryPage() {
  const [kind, setKind] = useState<Filter>("all");
  const [project, setProject] = useState("");
  const [rejected, setRejected] = useState(false);
  const qs = new URLSearchParams({ limit: "200" });
  if (kind !== "all") qs.set("kind", kind);
  if (project) qs.set("project_id", project);
  if (rejected) qs.set("include_rejected", "true");
  const media = useApi<{ items: Row[]; usage: Usage }>(`/media?${qs}`, {
    poll: (d) => (d?.items.some((a) => a.state === "verifying" || a.state === "uploaded") ? 3000 : false),
  });
  const projects = useApi<{ items: Project[] }>("/projects?limit=100");
  const usage = media.data?.usage;

  return (
    <>
      <PageHead eyebrow="Create" title="Media library">
        Every photo, video and thumbnail across your projects. Files live in private storage and are shown through short-lived signed links.
      </PageHead>
      {usage && (
        <Panel title="Storage" description={usage.storage}>
          <Progress value={usage.limit_bytes ? usage.used_bytes / usage.limit_bytes : 0} label="Storage used" />
          <p className="faint num" style={{ margin: "8px 0 0" }}>
            {bytes(usage.used_bytes)} used of {bytes(usage.limit_bytes)}
            {usage.pending_bytes ? ` · ${bytes(usage.pending_bytes)} reserved by uploads in progress` : ""} · max {bytes(usage.limits.video_bytes)} per video,{" "}
            {bytes(usage.limits.image_bytes)} per photo
          </p>
        </Panel>
      )}
      <div className="row">
        <Segmented
          label="File type"
          value={kind}
          onChange={setKind}
          options={[
            { value: "all", label: "All" },
            { value: "image", label: "Photos" },
            { value: "video", label: "Videos" },
            { value: "thumbnail", label: "Thumbnails" },
          ]}
        />
        <label htmlFor="proj" className="sr-only">
          Project
        </label>
        <select id="proj" className="select input" style={{ maxWidth: 260 }} value={project} onChange={(e) => setProject(e.target.value)}>
          <option value="">All projects</option>
          {projects.data?.items.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <label className="check">
          <input type="checkbox" checked={rejected} onChange={(e) => setRejected(e.target.checked)} /> Show rejected files
        </label>
      </div>
      {media.loading && !media.data ? (
        <LoadingPage label="Loading media" />
      ) : media.error && !media.data ? (
        <Notice tone="error" title="Couldn't load media">{media.error}</Notice>
      ) : !media.data?.items.length ? (
        <Empty title="No media here yet" action={<Link className="btn primary" href="/projects/new">Create a project</Link>}>
          Photos and videos are added inside a product project.
        </Empty>
      ) : (
        <ul className="media-grid" style={{ listStyle: "none", margin: 0, padding: 0 }}>
          {media.data.items.map((a) => {
            const href = a.kind === "video" ? `/videos/${a.id}` : `/projects/${a.project_id}?tab=${a.kind === "image" ? "photos" : "thumbnails"}`;
            return (
              <li key={a.id} className="media-card">
                <Link href={href} style={{ textDecoration: "none" }}>
                  <div className="thumb">
                    <AssetThumb asset={a} alt={a.kind === "image" ? `${angleLabel(a.angle)} photo of ${a.project_name}` : `${a.kind} for ${a.project_name}`} />
                    {a.is_sample && <span className="badge sim">Sample</span>}
                  </div>
                  <div className="meta">
                    <strong className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
                      <KindIcon kind={a.kind} size={14} />
                      <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{a.original_filename}</span>
                    </strong>
                    <span className="faint">{a.project_name}</span>
                    <span className="faint num">
                      {a.kind === "video" ? duration(a.duration_ms) : a.kind === "image" ? angleLabel(a.angle) : "Thumbnail"} · {bytes(a.size_bytes ?? a.declared_size)}
                    </span>
                    {a.state !== "ready" && <span className={`badge ${a.state === "rejected" ? "critical" : "teal"}`}>{a.state === "rejected" ? "Rejected" : "Verifying"}</span>}
                  </div>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}
