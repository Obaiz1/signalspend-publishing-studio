import { api, ApiError } from "./api";
import type { Asset, AssetKind } from "./types";

const EXT_MIME: Record<string, string> = { mp4: "video/mp4", m4v: "video/mp4", png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", webp: "image/webp" };

export function mimeOf(file: File): string {
  if (file.type) return file.type;
  const ext = file.name.split(".").pop()?.toLowerCase() || "";
  return EXT_MIME[ext] || "application/octet-stream";
}

interface InitResponse {
  asset: Asset;
  upload: { method?: string; url: string; headers: Record<string, string> };
  expires_at: string;
}

/** PUT the bytes straight to private storage (signed URL), so large videos never pass through the web server. */
function put(url: string, headers: Record<string, string>, file: File, onProgress?: (f: number) => void, signal?: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    for (const [k, v] of Object.entries(headers)) {
      if (k.toLowerCase() !== "content-length" && k.toLowerCase() !== "host") xhr.setRequestHeader(k, v);
    }
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total);
    };
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new ApiError(xhr.status, "storage_put_failed", `Storage refused the upload (${xhr.status}). Try again.`));
    xhr.onerror = () => reject(new ApiError(0, "network", "The upload was interrupted. Check your connection and try again."));
    xhr.onabort = () => reject(new ApiError(0, "aborted", "Upload cancelled."));
    signal?.addEventListener("abort", () => xhr.abort());
    xhr.send(file);
  });
}

export async function uploadAsset(
  projectId: string,
  kind: AssetKind,
  file: File,
  opts: { angle?: string | null; label?: string; onProgress?: (f: number) => void; signal?: AbortSignal } = {},
): Promise<Asset> {
  const init = await api<InitResponse>("/media/uploads/init", {
    method: "POST",
    body: { project_id: projectId, kind, filename: file.name.slice(0, 255), mime: mimeOf(file), size: file.size, angle: opts.angle ?? null, label: opts.label ?? "" },
  });
  try {
    await put(init.upload.url, init.upload.headers || {}, file, opts.onProgress, opts.signal);
  } catch (e) {
    await api(`/media/uploads/${init.asset.id}/abort`, { method: "POST" }).catch(() => undefined);
    throw e;
  }
  return api<Asset>(`/media/uploads/${init.asset.id}/complete`, { method: "POST" });
}
