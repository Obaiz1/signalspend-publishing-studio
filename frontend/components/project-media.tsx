"use client";

import { ArrowDown, ArrowUp, Send, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { api, ApiError, errorText } from "@/lib/api";
import { bytes, duration } from "@/lib/format";
import type { Asset } from "@/lib/types";
import { AssetThumb, Uploader, VideoPlayer } from "./media";
import { ConfirmDialog, Notice } from "./ui";

const ANGLE_LABEL: Record<string, string> = {
  front: "Front",
  back: "Back",
  left: "Left side",
  right: "Right side",
  top: "Top",
  detail: "Detail / close-up",
  "in-use": "In use",
  other: "Other",
};
export const angleLabel = (a: string | null) => (a ? ANGLE_LABEL[a] || a : "Unlabelled");

function useDelete(onDone: () => void) {
  const [target, setTarget] = useState<Asset | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dialog = (
    <ConfirmDialog
      open={!!target}
      title={`Delete ${target?.kind === "video" ? "this video" : "this image"}?`}
      confirmLabel="Delete file"
      busy={busy}
      onClose={() => {
        setTarget(null);
        setError("");
      }}
      onConfirm={async () => {
        if (!target) return;
        setBusy(true);
        setError("");
        try {
          await api(`/media/${target.id}`, { method: "DELETE" });
          setTarget(null);
          onDone();
        } catch (e) {
          setError(e instanceof ApiError && e.code === "asset_in_use" ? "This file is used by an active schedule. Cancel or edit that schedule first." : errorText(e));
        } finally {
          setBusy(false);
        }
      }}
    >
      <span>
        <strong>{target?.original_filename}</strong> is removed from private storage. Videos already uploaded to YouTube are not affected.
      </span>
      {error && <span className="field-error" role="alert" style={{ display: "block", marginTop: 8 }}>{error}</span>}
    </ConfirmDialog>
  );
  return { ask: setTarget, dialog };
}

export function ImageManager({ projectId, images, angles, maxBytes, maxCount, onChange }: { projectId: string; images: Asset[]; angles: string[]; maxBytes: number; maxCount: number; onChange: () => void }) {
  const [angle, setAngle] = useState(angles.find((a) => !images.some((i) => i.angle === a)) || "front");
  const [error, setError] = useState("");
  const del = useDelete(onChange);
  const sorted = [...images].sort((a, b) => a.sort_order - b.sort_order);
  const missing = angles.filter((a) => a !== "other" && !images.some((i) => i.angle === a));

  async function move(idx: number, dir: -1 | 1) {
    const order = sorted.map((i) => i.id);
    const j = idx + dir;
    if (j < 0 || j >= order.length) return;
    [order[idx], order[j]] = [order[j], order[idx]];
    setError("");
    try {
      await api(`/projects/${projectId}/images/reorder`, { method: "POST", body: { order } });
      onChange();
    } catch (e) {
      setError(errorText(e));
    }
  }

  return (
    <div className="stack">
      <div className="row" style={{ alignItems: "flex-end" }}>
        <div className="field" style={{ minWidth: 200 }}>
          <label htmlFor="angle-next">Angle for the next upload</label>
          <select id="angle-next" className="select input" value={angle} onChange={(e) => setAngle(e.target.value)}>
            {angles.map((a) => (
              <option key={a} value={a}>
                {angleLabel(a)}
              </option>
            ))}
          </select>
        </div>
        <span className="faint" style={{ paddingBottom: 10 }}>
          {images.length}/{maxCount} photos{missing.length ? ` · not yet covered: ${missing.map(angleLabel).join(", ")}` : " · all main angles covered"}
        </span>
      </div>
      {images.length < maxCount ? (
        <Uploader projectId={projectId} kind="image" multiple angle={angle} maxBytes={maxBytes} onUploaded={onChange} label="Add product photos" help={`PNG, JPEG or WebP · up to ${bytes(maxBytes)} each`} />
      ) : (
        <Notice tone="info">This project has the maximum of {maxCount} photos. Delete one to add another.</Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      {sorted.length > 0 && (
        <ul className="media-grid" style={{ listStyle: "none", margin: 0, padding: 0 }}>
          {sorted.map((img, idx) => (
            <li key={img.id} className="media-card">
              <div className="thumb">
                <AssetThumb asset={img} alt={`${angleLabel(img.angle)} view`} />
                {idx === 0 && <span className="badge teal">Cover</span>}
              </div>
              <div className="meta">
                <label className="sr-only" htmlFor={`angle-${img.id}`}>
                  Angle of {img.original_filename}
                </label>
                <select
                  id={`angle-${img.id}`}
                  className="select input"
                  style={{ minHeight: 34, fontSize: 13 }}
                  value={img.angle || "other"}
                  onChange={async (e) => {
                    try {
                      await api(`/media/${img.id}`, { method: "PATCH", body: { angle: e.target.value } });
                      onChange();
                    } catch (err) {
                      setError(errorText(err));
                    }
                  }}
                >
                  {angles.map((a) => (
                    <option key={a} value={a}>
                      {angleLabel(a)}
                    </option>
                  ))}
                </select>
                <span className="faint num">
                  {img.width && img.height ? `${img.width}×${img.height}` : "—"} · {bytes(img.size_bytes ?? img.declared_size)}
                </span>
                <div className="row" style={{ gap: 4 }}>
                  <button className="btn ghost sm" type="button" aria-label={`Move ${angleLabel(img.angle)} photo earlier`} disabled={idx === 0} onClick={() => move(idx, -1)}>
                    <ArrowUp size={14} aria-hidden="true" />
                  </button>
                  <button className="btn ghost sm" type="button" aria-label={`Move ${angleLabel(img.angle)} photo later`} disabled={idx === sorted.length - 1} onClick={() => move(idx, 1)}>
                    <ArrowDown size={14} aria-hidden="true" />
                  </button>
                  <button className="btn ghost sm" type="button" aria-label={`Delete ${angleLabel(img.angle)} photo`} onClick={() => del.ask(img)} style={{ marginLeft: "auto" }}>
                    <Trash2 size={14} aria-hidden="true" />
                  </button>
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
      {del.dialog}
    </div>
  );
}

export function VideoFacts({ v }: { v: Asset }) {
  return (
    <dl className="dl">
      <dt>File</dt>
      <dd>{v.original_filename}</dd>
      <dt>Size</dt>
      <dd className="num">{bytes(v.size_bytes ?? v.declared_size)}</dd>
      <dt>Duration</dt>
      <dd className="num">{duration(v.duration_ms)}</dd>
      <dt>Resolution</dt>
      <dd className="num">{v.width && v.height ? `${v.width}×${v.height}${v.height > v.width ? " (vertical)" : ""}` : "—"}</dd>
      <dt>Codecs</dt>
      <dd>{[v.video_codec, v.audio_codec].filter(Boolean).join(" + ") || "—"}</dd>
      <dt>Checksum</dt>
      <dd className="mono" title={v.sha256 || undefined}>{v.sha256 ? `${v.sha256.slice(0, 16)}…` : "—"}</dd>
    </dl>
  );
}

export function VideoManager({ projectId, videos, maxBytes, onChange }: { projectId: string; videos: Asset[]; maxBytes: number; onChange: () => void }) {
  const del = useDelete(onChange);
  return (
    <div className="stack">
      <Uploader
        projectId={projectId}
        kind="video"
        maxBytes={maxBytes}
        onUploaded={onChange}
        label="Upload the finished MP4"
        help={`MP4 (H.264/AAC recommended) · up to ${bytes(maxBytes)} · verified on the server before it can be scheduled`}
      />
      {videos.map((v) => (
        <article key={v.id} className="panel flat stack">
          <div className="row between">
            <strong style={{ overflowWrap: "anywhere" }}>{v.original_filename}</strong>
            <span className={`badge ${v.state === "ready" ? "ok" : v.state === "rejected" ? "critical" : "teal"}`}>
              {v.state === "ready" ? "Verified" : v.state === "rejected" ? "Rejected" : v.state === "verifying" ? "Verifying…" : "Waiting for upload"}
            </span>
          </div>
          {v.state === "ready" && (
            <div className="grid cols-main-side" style={{ alignItems: "start" }}>
              <VideoPlayer asset={v} title={v.original_filename} />
              <div className="stack">
                <VideoFacts v={v} />
                <div className="btn-row">
                  <Link className="btn primary sm" href={`/publish/new?project=${projectId}&video=${v.id}`}>
                    <Send size={14} aria-hidden="true" /> Schedule this video
                  </Link>
                  <Link className="btn sm" href={`/videos/${v.id}`}>
                    Details
                  </Link>
                  <button className="btn danger sm" type="button" onClick={() => del.ask(v)}>
                    <Trash2 size={14} aria-hidden="true" /> Delete
                  </button>
                </div>
              </div>
            </div>
          )}
          {v.state === "rejected" && (
            <Notice tone="error" title="This file can't be published">
              {v.reject_reason || "It failed verification."}{" "}
              <button className="btn sm" type="button" onClick={() => del.ask(v)}>
                Remove it
              </button>
            </Notice>
          )}
          {(v.state === "verifying" || v.state === "uploaded") && <p className="faint" style={{ margin: 0 }}>The worker is checking the container, duration and codecs. This page updates automatically.</p>}
        </article>
      ))}
      {del.dialog}
    </div>
  );
}

export function ThumbnailManager({ projectId, thumbnails, maxBytes, onChange }: { projectId: string; thumbnails: Asset[]; maxBytes: number; onChange: () => void }) {
  const del = useDelete(onChange);
  return (
    <div className="stack">
      <Uploader projectId={projectId} kind="thumbnail" maxBytes={maxBytes} onUploaded={onChange} label="Add a custom thumbnail" help={`JPEG or PNG · at least 640×360 (1280×720 recommended) · up to ${bytes(maxBytes)}`} />
      {thumbnails.length > 0 && (
        <ul className="media-grid" style={{ listStyle: "none", margin: 0, padding: 0 }}>
          {thumbnails.map((t) => (
            <li key={t.id} className="media-card">
              <div className="thumb" style={{ aspectRatio: "16 / 9" }}>
                <AssetThumb asset={t} alt="Custom thumbnail" />
              </div>
              <div className="meta">
                <span className="faint num">
                  {t.width && t.height ? `${t.width}×${t.height}` : "—"} · {bytes(t.size_bytes ?? t.declared_size)}
                </span>
                <button className="btn ghost sm" type="button" onClick={() => del.ask(t)}>
                  <Trash2 size={14} aria-hidden="true" /> Delete
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <p className="faint" style={{ margin: 0 }}>Custom thumbnails need a verified YouTube channel (phone verification). If YouTube refuses it, a public release is held until you decide.</p>
      {del.dialog}
    </div>
  );
}

export function BriefPanel({ projectId }: { projectId: string }) {
  const [brief, setBrief] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  return (
    <div className="stack">
      <p className="muted" style={{ margin: 0 }}>
        This studio does not generate video. Copy the brief into the external tool you use (or hand it to an editor), then upload the finished MP4
        here.
      </p>
      {brief === null ? (
        <div className="btn-row">
          <button
            className="btn"
            type="button"
            onClick={async () => {
              try {
                const r = await api<{ brief: string }>(`/projects/${projectId}/brief`);
                setBrief(r.brief);
              } catch (e) {
                setError(errorText(e));
              }
            }}
          >
            Generate the brief
          </button>
          {error && <span className="field-error">{error}</span>}
        </div>
      ) : (
        <>
          <label htmlFor="brief" className="sr-only">
            External video brief
          </label>
          <textarea id="brief" className="input mono" readOnly rows={14} value={brief} style={{ fontSize: 12.5 }} />
          <div className="btn-row">
            <button
              className="btn primary sm"
              type="button"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(brief);
                  setCopied(true);
                  setTimeout(() => setCopied(false), 2500);
                } catch {
                  setError("Copy failed — select the text and copy it manually.");
                }
              }}
            >
              {copied ? "Copied" : "Copy brief"}
            </button>
            <span role="status" className="faint">
              {copied ? "Brief copied to the clipboard." : ""}
            </span>
            {error && <span className="field-error">{error}</span>}
          </div>
        </>
      )}
    </div>
  );
}
