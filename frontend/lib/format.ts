import type { Meta } from "./types";

export function bytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB"];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v >= 100 ? 0 : 1)} ${units[i]}`;
}

export function duration(ms: number | null | undefined): string {
  if (!ms && ms !== 0) return "—";
  const s = Math.round(ms / 1000);
  const m = Math.floor(s / 60);
  return `${m}:${String(s % 60).padStart(2, "0")}`;
}

/** Absolute date-time in an explicit IANA zone, with the zone abbreviation. */
export function dateTime(iso: string | null | undefined, timeZone?: string, opts: Intl.DateTimeFormatOptions = {}): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  try {
    return new Intl.DateTimeFormat("en-GB", {
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      timeZone,
      timeZoneName: "short",
      ...opts,
    }).format(d);
  } catch {
    return d.toISOString();
  }
}

export function dateOnly(iso: string, timeZone?: string): string {
  return dateTime(iso, timeZone, { hour: undefined, minute: undefined, timeZoneName: undefined, weekday: "short" });
}

export function timeOnly(iso: string, timeZone?: string): string {
  return dateTime(iso, timeZone, { day: undefined, month: undefined, year: undefined, timeZoneName: undefined });
}

export function relative(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "—";
  const diff = new Date(iso).getTime() - now.getTime();
  const abs = Math.abs(diff);
  const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  const table: [number, Intl.RelativeTimeFormatUnit][] = [
    [60_000, "second"],
    [3_600_000, "minute"],
    [86_400_000, "hour"],
    [604_800_000, "day"],
    [2_629_800_000, "week"],
    [31_557_600_000, "month"],
  ];
  const divisors: Record<string, number> = { second: 1000, minute: 60_000, hour: 3_600_000, day: 86_400_000, week: 604_800_000, month: 2_629_800_000, year: 31_557_600_000 };
  for (const [limit, unit] of table) {
    if (abs < limit) return rtf.format(Math.round(diff / divisors[unit]), unit);
  }
  return rtf.format(Math.round(diff / divisors.year), "year");
}

/** YYYY-MM-DD and HH:MM parts of an instant as seen in a zone. */
export function zonedParts(date: Date, timeZone: string): { date: string; time: string; y: number; m: number; d: number } {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const get = (t: string) => parts.find((p) => p.type === t)?.value || "00";
  const y = Number(get("year"));
  const m = Number(get("month"));
  const d = Number(get("day"));
  return { date: `${get("year")}-${get("month")}-${get("day")}`, time: `${get("hour")}:${get("minute")}`, y, m, d };
}

export function timezones(): string[] {
  try {
    const list = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone");
    if (list && list.length) return list.includes("UTC") ? list : ["UTC", ...list];
  } catch {
    /* fall through */
  }
  return ["UTC", "Asia/Karachi", "Asia/Dubai", "Europe/London", "Europe/Berlin", "America/New_York", "America/Los_Angeles", "Asia/Singapore"];
}

/** Where media is kept, in plain words, for this server's mode. */
export function storagePlace(meta: Pick<Meta, "storage"> | null | undefined): string {
  if (meta?.storage === "database-demo") return "the hosted demo's private database";
  if (meta?.storage === "cloudflare-r2") return "Cloudflare R2";
  return "local demo storage on this machine";
}

export const VISIBILITY_LABEL: Record<string, string> = { private: "Private", unlisted: "Unlisted", public: "Public" };
export const STRATEGY_LABEL: Record<string, string> = {
  upload_at_time: "Upload at the scheduled time",
  publish_at_time: "Upload early, YouTube releases at the time",
};

export function toneBadge(tone: string): string {
  return { ok: "ok", info: "teal", progress: "teal", warn: "amber", critical: "critical", neutral: "neutral" }[tone] || "neutral";
}

export function eventLabel(type: string): string {
  const map: Record<string, string> = {
    "schedule.created": "Schedule created",
    "schedule.approved": "Approved for publishing",
    "schedule.updated": "Schedule edited",
    "schedule.upload_started": "Upload started",
    "schedule.upload_resumed": "Upload resumed from the confirmed offset",
    "schedule.uploaded": "Upload finished (video is private on YouTube)",
    "schedule.processed": "YouTube finished processing",
    "schedule.thumbnail_set": "Custom thumbnail set",
    "schedule.thumbnail_failed": "Custom thumbnail refused",
    "schedule.thumbnail_replaced": "Thumbnail replaced",
    "schedule.default_thumbnail_accepted": "YouTube's default thumbnail accepted",
    "schedule.armed": "Release scheduled on YouTube",
    "schedule.completed": "Finished and verified",
    "schedule.retry_scheduled": "Temporary problem — retry scheduled",
    "schedule.retry_now": "Retry requested",
    "schedule.retry_approved": "New attempt approved",
    "schedule.needs_review": "Held for your review",
    "schedule.needs_reconnect": "Paused — channel needs reconnecting",
    "schedule.resumed_after_reconnect": "Resumed after reconnect",
    "schedule.failed": "Failed",
    "schedule.cancel_requested": "Cancellation requested",
    "schedule.cancelled": "Cancelled",
    "schedule.deleted": "Removed from the queue",
    "schedule.reconciled": "Checked against YouTube",
    "schedule.remote_change_requested": "Change requested on YouTube",
    "schedule.remote_change_applied": "Change confirmed on YouTube",
    "channel.connected": "Channel connected",
    "channel.reconnected": "Channel reconnected",
    "channel.disconnected": "Channel disconnected",
    "channel.reconnect_required": "Channel needs reconnecting",
    "project.created": "Project created",
    "project.updated": "Project updated",
    "project.deleted": "Project deleted",
    "media.uploaded": "Media uploaded",
    "media.ready": "Media verified",
    "media.rejected": "Media rejected",
    "media.deleted": "Media deleted",
    "account.created": "Account created",
    "auth.login": "Signed in",
    "auth.password_changed": "Password changed",
  };
  return map[type] || type.replace(/[._]/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

function offsetMs(utcMs: number, timeZone: string): number {
  const p = new Intl.DateTimeFormat("en-US", {
    timeZone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).formatToParts(new Date(utcMs));
  const g = (t: string) => Number(p.find((x) => x.type === t)?.value);
  return Date.UTC(g("year"), g("month") - 1, g("day"), g("hour"), g("minute"), g("second")) - utcMs;
}

/** Browser-side preview of local wall time to UTC. The server is authoritative (it rejects DST gaps and asks about folds). */
export function previewUtc(date: string, time: string, timeZone: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  const t = /^(\d{2}):(\d{2})$/.exec(time);
  if (!m || !t) return null;
  try {
    const naive = Date.UTC(+m[1], +m[2] - 1, +m[3], +t[1], +t[2]);
    let guess = naive - offsetMs(naive, timeZone);
    guess = naive - offsetMs(guess, timeZone);
    return new Date(guess);
  } catch {
    return null;
  }
}
