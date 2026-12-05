"use client";

import { FlaskConical } from "lucide-react";
import { toneBadge } from "@/lib/format";
import type { Schedule, WorkerStatus } from "@/lib/types";

export function StatusBadge({ s }: { s: Pick<Schedule, "status_label" | "status_tone"> }) {
  return (
    <span className={`badge ${toneBadge(s.status_tone)}`}>
      <span className={`dot${s.status_tone === "progress" ? " pulse" : ""}`} aria-hidden="true" />
      {s.status_label}
    </span>
  );
}

export function SimBadge({ label = "Simulated" }: { label?: string }) {
  return (
    <span className="badge sim" title="Demo mode: nothing is sent to YouTube or Cloudflare R2">
      <FlaskConical size={12} aria-hidden="true" />
      {label}
    </span>
  );
}

const WORKER_TEXT: Record<WorkerStatus["status"], [string, string]> = {
  online: ["ok", "Worker online"],
  stale: ["amber", "Worker not responding"],
  stopped: ["amber", "Worker stopped"],
  never_seen: ["critical", "Worker not started"],
};

export function WorkerPill({ w }: { w: WorkerStatus }) {
  const [tone, text] = WORKER_TEXT[w.status];
  return (
    <span className={`badge ${tone}`} title={w.last_seen_at ? `Last heartbeat ${new Date(w.last_seen_at).toLocaleString()}` : "No heartbeat recorded"}>
      <span className={`dot${w.status === "online" ? " pulse" : ""}`} aria-hidden="true" />
      {text}
    </span>
  );
}
