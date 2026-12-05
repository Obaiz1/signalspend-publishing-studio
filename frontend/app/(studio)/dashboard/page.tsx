"use client";

import { ArrowRight, CheckCircle2, Circle, FolderPlus, Send, Tv } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { StatusBadge, WorkerPill } from "@/components/status";
import { Empty, Kpi, LoadingPage, Notice, PageHead, Panel, Progress } from "@/components/ui";
import { bytes, dateTime, eventLabel, relative, storagePlace } from "@/lib/format";
import { useApi, useNow } from "@/lib/hooks";
import { useSession, useTimezone } from "@/lib/session";
import type { Dashboard, Schedule } from "@/lib/types";

function ScheduleRow({ s, tz, now }: { s: Schedule; tz: string; now: Date }) {
  return (
    <li className="row between" style={{ padding: "10px 0", borderBottom: "1px solid var(--line)" }}>
      <div style={{ minWidth: 0, flex: "1 1 240px" }}>
        <Link href={`/queue/${s.id}`} style={{ fontWeight: 700, textDecoration: "none" }}>
          {s.title}
        </Link>
        <div className="faint">
          {s.project_name} · {s.channel_title}
        </div>
      </div>
      <div style={{ textAlign: "right" }}>
        <StatusBadge s={s} />
        <div className="faint num" title={dateTime(s.scheduled_at_utc, "UTC")}>
          {dateTime(s.scheduled_at_utc, tz)} · {relative(s.scheduled_at_utc, now)}
        </div>
      </div>
    </li>
  );
}

function Checklist({ d }: { d: Dashboard }) {
  const total = Object.values(d.counts).reduce((a, b) => a + b, 0);
  const steps = [
    { done: d.project_count > 0, label: "Create a product project and add photos", href: "/projects/new", icon: FolderPlus },
    { done: d.storage.counts.video > 0, label: "Upload the finished MP4 from your video tool", href: "/media", icon: FolderPlus },
    { done: d.channels.length > 0, label: "Connect a YouTube channel", href: "/channels", icon: Tv },
    { done: total > 0, label: "Schedule your first upload", href: "/publish/new", icon: Send },
  ];
  if (steps.every((s) => s.done)) return null;
  return (
    <Panel title="Get started" description="Four steps from product photos to a scheduled YouTube upload.">
      <ol className="stack tight" style={{ listStyle: "none", margin: 0, padding: 0 }}>
        {steps.map((s) => (
          <li key={s.label} className="row between">
            <span className="row">
              {s.done ? <CheckCircle2 size={18} color="var(--ok)" aria-label="Done" /> : <Circle size={18} color="var(--text-3)" aria-label="To do" />}
              <span style={s.done ? { color: "var(--text-3)", textDecoration: "line-through" } : undefined}>{s.label}</span>
            </span>
            {!s.done && (
              <Link className="btn sm" href={s.href}>
                Start <ArrowRight size={14} aria-hidden="true" />
              </Link>
            )}
          </li>
        ))}
      </ol>
    </Panel>
  );
}

function DashboardView() {
  const tz = useTimezone();
  const now = useNow();
  const { user, meta } = useSession();
  const params = useSearchParams();
  const { data: d, error, loading } = useApi<Dashboard>("/dashboard", { poll: 10_000 });
  if (loading && !d) return <LoadingPage label="Loading dashboard" />;
  if (!d) return <Notice tone="error" title="Couldn't load the dashboard">{error}</Notice>;
  const rate = d.success_rate;
  const used = d.storage.limit_bytes ? d.storage.used_bytes / d.storage.limit_bytes : 0;
  return (
    <>
      <PageHead
        eyebrow="Overview"
        title={`Hello, ${user?.display_name?.split(" ")[0] || "there"}`}
        actions={
          <>
            <WorkerPill w={d.worker} />
            <Link className="btn primary" href="/publish/new">
              <Send size={16} aria-hidden="true" /> Schedule a video
            </Link>
          </>
        }
      >
        Times are shown in <strong>{tz}</strong>. Counts come straight from your stored schedules.
      </PageHead>
      {params.get("welcome") && <Notice tone="ok" title="Account created">You&apos;re signed in. Follow the steps below to schedule your first upload.</Notice>}
      {meta?.simulated && (
        <div className="sim-banner" role="note">
          <strong>Demo mode.</strong> Uploads go to a simulated YouTube channel and media stays in {storagePlace(meta)}. Results are labelled
          SIMULATED and never link to youtube.com.
        </div>
      )}
      {d.worker.status !== "online" && meta?.worker?.schedule === "periodic" && (
        <Notice tone="warn" title="The publishing worker has not run recently">
          On this hosted demo a scheduler wakes the worker about every {meta.worker.period_minutes} minutes. Uploads that are due wait until its next
          run; nothing is lost.
        </Notice>
      )}
      {d.worker.status !== "online" && meta?.worker?.schedule !== "periodic" && (
        <Notice tone="warn" title="The publishing worker is not running">
          Scheduled uploads start only while the background worker is online. Start it with <code>python -m publishing_studio.worker</code> or{" "}
          <code>docker compose up worker</code>.
        </Notice>
      )}
      <div className="kpis" aria-label="Publishing summary">
        <Kpi label="Scheduled" value={String(d.counts.scheduled)} sub={`${d.next_7_days} in the next 7 days`} />
        <Kpi label="In progress / pending" value={String(d.counts.pending)} sub="Uploading, processing or waiting on you" />
        <Kpi label="Successful" value={String(d.counts.success)} sub="Uploaded and verified" />
        <Kpi label="Failed" value={String(d.counts.failed)} sub="Need a retry or edit" />
        <Kpi
          label="Success rate"
          value={rate.percent === null ? "No results yet" : `${rate.percent.toFixed(0)}%`}
          na={rate.percent === null}
          sub={`${rate.succeeded} of ${rate.finished} finished`}
        />
      </div>
      <Checklist d={d} />
      <div className="grid cols-main-side">
        <Panel title="Upcoming" description="The next uploads the worker will run." actions={<Link className="btn sm ghost" href="/calendar">Calendar</Link>}>
          {d.upcoming.length ? (
            <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
              {d.upcoming.map((s) => (
                <ScheduleRow key={s.id} s={s} tz={tz} now={now} />
              ))}
            </ul>
          ) : (
            <Empty title="Nothing scheduled">
              Pick a verified video and a connected channel to schedule an upload.{" "}
              <Link href="/publish/new">Schedule a video</Link>
            </Empty>
          )}
        </Panel>
        <div className="grid">
          <Panel title="Channels" actions={<Link className="btn sm ghost" href="/channels">Manage</Link>}>
            {d.channels.length ? (
              <ul className="stack tight" style={{ listStyle: "none", margin: 0, padding: 0 }}>
                {d.channels.map((c) => (
                  <li key={c.id} className="row between">
                    <span style={{ fontWeight: 650 }}>{c.channel_title}</span>
                    <span className={`badge ${c.status === "active" ? "ok" : "amber"}`}>{c.status === "active" ? "Connected" : "Reconnect needed"}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted" style={{ margin: 0 }}>
                No channel connected yet. <Link href="/channels">Connect YouTube</Link>
              </p>
            )}
          </Panel>
          <Panel title="Storage" description={d.storage.storage}>
            <Progress value={used} label="Storage used" />
            <p className="faint num" style={{ margin: "8px 0 0" }}>
              {bytes(d.storage.used_bytes)} of {bytes(d.storage.limit_bytes)} · {plural(d.storage.counts.image, "image")} · {plural(d.storage.counts.video, "video")} ·{" "}
              {plural(d.storage.counts.thumbnail, "thumbnail")}
            </p>
          </Panel>
        </div>
      </div>
      <div className="grid cols-2">
        <Panel title="Recent results" actions={<Link className="btn sm ghost" href="/queue?group=success">All results</Link>}>
          {d.recent_published.length ? (
            <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
              {d.recent_published.map((s) => (
                <ScheduleRow key={s.id} s={s} tz={tz} now={now} />
              ))}
            </ul>
          ) : (
            <p className="muted" style={{ margin: 0 }}>Finished uploads appear here with the status YouTube confirmed.</p>
          )}
        </Panel>
        <Panel title="Activity">
          {d.activity.length ? (
            <ul className="stack tight" style={{ listStyle: "none", margin: 0, padding: 0 }}>
              {d.activity.slice(0, 8).map((a) => (
                <li key={a.id} className="row between" style={{ fontSize: 13.5 }}>
                  <span style={{ minWidth: 0 }}>
                    {eventLabel(a.type)}
                    {typeof a.details.title === "string" && <span className="faint"> · {a.details.title}</span>}
                  </span>
                  <span className="faint num" title={dateTime(a.at, tz)}>
                    {relative(a.at, now)}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted" style={{ margin: 0 }}>No activity yet.</p>
          )}
        </Panel>
      </div>
      <p className="faint" style={{ margin: 0 }}>{d.counts_note}</p>
    </>
  );
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export default function DashboardPage() {
  return (
    <Suspense fallback={<LoadingPage label="Loading dashboard" />}>
      <DashboardView />
    </Suspense>
  );
}
