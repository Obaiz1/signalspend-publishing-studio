"use client";

import { Film, ImageIcon, Loader2, UploadCloud } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, errorText } from "@/lib/api";
import { bytes } from "@/lib/format";
import type { Asset, AssetKind } from "@/lib/types";
import { uploadAsset } from "@/lib/upload";
import { Progress } from "./ui";

// Signed preview URLs expire; cache them briefly per asset.
const previewCache = new Map<string, { url: string; until: number }>();

export function usePreviewUrl(asset: Pick<Asset, "id" | "state"> | null | undefined): { url: string | null; error: string } {
  const [state, setState] = useState<{ id: string; url: string | null; error: string }>({ id: "", url: null, error: "" });
  const id = asset?.id;
  const ready = asset?.state === "ready";
  useEffect(() => {
    if (!id || !ready) return;
    const cached = previewCache.get(id);
    if (cached && cached.until > Date.now()) {
      queueMicrotask(() => setState({ id, url: cached.url, error: "" }));
      return;
    }
    let live = true;
    api<{ url: string; expires_at: number }>(`/media/${id}/preview`)
      .then((r) => {
        previewCache.set(id, { url: r.url, until: Math.min(r.expires_at * 1000 - 60_000, Date.now() + 8 * 60_000) });
        if (live) setState({ id, url: r.url, error: "" });
      })
      .catch((e) => live && setState({ id, url: null, error: errorText(e) }));
    return () => {
      live = false;
    };
  }, [id, ready]);
  if (!id || !ready || state.id !== id) return { url: null, error: "" };
  return { url: state.url, error: state.error };
}

export function AssetThumb({ asset, alt }: { asset: Asset; alt: string }) {
  const { url } = usePreviewUrl(asset);
  if (asset.state !== "ready") {
    return (
      <div className="faint" style={{ display: "grid", placeItems: "center", gap: 6, padding: 12, textAlign: "center" }}>
        {asset.state === "rejected" ? "Rejected" : <Loader2 className="spin" size={20} aria-hidden="true" />}
        <span>{asset.state === "rejected" ? asset.reject_reason || "File failed verification" : asset.state === "verifying" ? "Verifying…" : "Waiting for upload"}</span>
      </div>
    );
  }
  if (!url) return <div className="skeleton" style={{ width: "100%", height: "100%" }} aria-hidden="true" />;
  if (asset.kind === "video") {
    return <video src={url} muted preload="metadata" aria-label={alt} />;
  }
  // Signed, short-lived private URLs: next/image optimisation would cache them server-side, so use <img>.
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={url} alt={alt} loading="lazy" />;
}

export function VideoPlayer({ asset, title }: { asset: Asset; title: string }) {
  const { url, error } = usePreviewUrl(asset);
  if (error) return <p className="field-error">{error}</p>;
  if (!url) return <div className="skeleton" style={{ aspectRatio: "16 / 9" }} aria-hidden="true" />;
  return (
    // Product videos are user-supplied; captions are added on YouTube, not in this preview.
    <video className="player" src={url} controls preload="metadata" aria-label={`Preview: ${title}`} />
  );
}

export function KindIcon({ kind, size = 16 }: { kind: AssetKind; size?: number }) {
  return kind === "video" ? <Film size={size} aria-hidden="true" /> : <ImageIcon size={size} aria-hidden="true" />;
}

interface Item {
  key: string;
  name: string;
  size: number;
  progress: number;
  phase: "uploading" | "verifying" | "done" | "error";
  error?: string;
}

const ACCEPT: Record<AssetKind, string> = {
  image: "image/png,image/jpeg,image/webp",
  thumbnail: "image/png,image/jpeg",
  video: "video/mp4",
};

/** Accessible file picker + drop target that uploads straight to signed storage and reports each file. */
export function Uploader({
  projectId,
  kind,
  multiple,
  maxBytes,
  angle,
  onUploaded,
  label,
  help,
}: {
  projectId: string;
  kind: AssetKind;
  multiple?: boolean;
  maxBytes: number;
  angle?: string | null;
  onUploaded: (a: Asset) => void;
  label: string;
  help?: ReactNode;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [items, setItems] = useState<Item[]>([]);
  const patch = (key: string, p: Partial<Item>) => setItems((xs) => xs.map((x) => (x.key === key ? { ...x, ...p } : x)));

  async function handle(files: FileList | File[]) {
    const list = Array.from(files).slice(0, multiple ? 10 : 1);
    for (const file of list) {
      const key = `${file.name}-${file.size}-${Math.random().toString(36).slice(2, 7)}`;
      if (file.size > maxBytes) {
        setItems((xs) => [...xs, { key, name: file.name, size: file.size, progress: 0, phase: "error", error: `Larger than the ${bytes(maxBytes)} limit.` }]);
        continue;
      }
      setItems((xs) => [...xs, { key, name: file.name, size: file.size, progress: 0, phase: "uploading" }]);
      try {
        const asset = await uploadAsset(projectId, kind, file, { angle, onProgress: (f) => patch(key, { progress: f }) });
        if (asset.state === "rejected") {
          patch(key, { phase: "error", error: asset.reject_reason || "The file failed verification." });
        } else {
          // The transfer is finished. Server-side verification (videos) is shown on the asset card itself,
          // which keeps updating; this row only reports the transfer and then clears itself.
          patch(key, { phase: asset.state === "ready" ? "done" : "verifying", progress: 1 });
          setTimeout(() => setItems((xs) => xs.filter((x) => x.key !== key)), 6000);
        }
        onUploaded(asset);
      } catch (e) {
        patch(key, { phase: "error", error: errorText(e) });
      }
    }
  }

  return (
    <div className="stack tight">
      <label
        htmlFor={id}
        className="dropzone"
        data-over={over}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          if (e.dataTransfer.files.length) void handle(e.dataTransfer.files);
        }}
      >
        <UploadCloud size={26} color="var(--teal)" aria-hidden="true" />
        <strong style={{ color: "var(--text)" }}>{label}</strong>
        <span className="faint">{help || `Drop a file here or choose one · up to ${bytes(maxBytes)}`}</span>
        <input
          ref={input}
          id={id}
          type="file"
          accept={ACCEPT[kind]}
          multiple={multiple}
          onChange={(e) => {
            if (e.target.files?.length) void handle(e.target.files);
            e.target.value = "";
          }}
        />
      </label>
      {items.length > 0 && (
        <ul className="stack tight" style={{ listStyle: "none", margin: 0, padding: 0 }} aria-live="polite">
          {items.map((it) => (
            <li key={it.key} className="panel flat" style={{ padding: 10 }}>
              <div className="row between" style={{ fontSize: 13 }}>
                <strong style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: "60%" }}>{it.name}</strong>
                <span className={`badge ${it.phase === "error" ? "critical" : it.phase === "done" ? "ok" : "teal"}`}>
                  {it.phase === "uploading" ? `Uploading ${Math.round(it.progress * 100)}%` : it.phase === "verifying" ? "Uploaded · checking it now" : it.phase === "done" ? "Uploaded and verified" : "Failed"}
                </span>
              </div>
              {it.phase === "uploading" && <div style={{ marginTop: 8 }}><Progress value={it.progress} label={`Uploading ${it.name}`} /></div>}
              {it.error && <p className="field-error" style={{ margin: "6px 0 0" }}>{it.error}</p>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
