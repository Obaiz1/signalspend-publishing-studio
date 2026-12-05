"use client";

import { ChevronLeft, ChevronRight, Send } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { StatusBadge } from "@/components/status";
import { LoadingPage, Notice, PageHead } from "@/components/ui";
import { dateTime, previewUtc, timeOnly, zonedParts } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useTimezone } from "@/lib/session";
import type { Schedule } from "@/lib/types";

const DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const pad = (n: number) => String(n).padStart(2, "0");
const ymd = (y: number, m: number, d: number) => `${y}-${pad(m)}-${pad(d)}`;

/** Calendar days (Monday-first) covering the month, as plain Y-M-D strings in the user's zone. */
// Calendar cell dates are plain local dates (YYYY-MM-DD); format them at noon UTC so no zone shifts the day.
const CELL_DATE = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", weekday: "long", day: "numeric", month: "long" });

function monthCells(year: number, month: number): { key: string; day: number; inMonth: boolean }[] {
  const first = new Date(Date.UTC(year, month - 1, 1));
  const lead = (first.getUTCDay() + 6) % 7;
  const daysIn = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const total = Math.ceil((lead + daysIn) / 7) * 7;
  return Array.from({ length: total }, (_, i) => {
    const d = new Date(Date.UTC(year, month - 1, 1 - lead + i));
    return { key: ymd(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()), day: d.getUTCDate(), inMonth: d.getUTCMonth() === month - 1 };
  });
}

export default function CalendarPage() {
  const tz = useTimezone();
  const today = zonedParts(new Date(), tz);
  const [cursor, setCursor] = useState({ y: today.y, m: today.m });
  const cells = useMemo(() => monthCells(cursor.y, cursor.m), [cursor]);
  // Query a padded UTC window around the visible grid; days are bucketed in the user's zone below.
  const from = previewUtc(cells[0].key, "00:00", tz);
  const to = previewUtc(cells[cells.length - 1].key, "23:59", tz);
  const qs = from && to ? `from=${encodeURIComponent(new Date(from.getTime() - 86_400_000).toISOString())}&to=${encodeURIComponent(new Date(to.getTime() + 86_400_000).toISOString())}` : "";
  const list = useApi<{ items: Schedule[] }>(qs ? `/schedules?limit=500&${qs}` : null, { poll: 20_000 });
  const byDay = useMemo(() => {
    const m = new Map<string, Schedule[]>();
    for (const s of list.data?.items || []) {
      if (s.status_group === "cancelled") continue;
      const k = zonedParts(new Date(s.scheduled_at_utc), tz).date;
      m.set(k, [...(m.get(k) || []), s]);
    }
    return m;
  }, [list.data, tz]);
  const monthName = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(cursor.y, cursor.m - 1, 1)));
  const shift = (n: number) => setCursor((c) => {
    const d = new Date(Date.UTC(c.y, c.m - 1 + n, 1));
    return { y: d.getUTCFullYear(), m: d.getUTCMonth() + 1 };
  });
  const agenda = cells.filter((c) => c.inMonth && byDay.get(c.key)?.length);

  return (
    <>
      <PageHead
        eyebrow="Publish"
        title="Calendar"
        actions={
          <Link className="btn primary" href="/publish/new">
            <Send size={16} aria-hidden="true" /> Schedule a video
          </Link>
        }
      >
        Scheduled, in-progress and finished uploads by day, in <strong>{tz}</strong>. Cancelled schedules are hidden.
      </PageHead>
      <div className="row between">
        <div className="row">
          <button className="btn sm" type="button" aria-label="Previous month" onClick={() => shift(-1)}>
            <ChevronLeft size={16} aria-hidden="true" />
          </button>
          <h2 className="section" aria-live="polite" style={{ minWidth: 170, textAlign: "center" }}>
            {monthName}
          </h2>
          <button className="btn sm" type="button" aria-label="Next month" onClick={() => shift(1)}>
            <ChevronRight size={16} aria-hidden="true" />
          </button>
          <button className="btn sm ghost" type="button" onClick={() => setCursor({ y: today.y, m: today.m })}>
            Today
          </button>
        </div>
        <div className="row faint" style={{ fontSize: 12.5 }}>
          <span className="tone-info">● Scheduled / in progress</span>
          <span className="tone-ok">● Done</span>
          <span className="tone-warn">● Needs attention</span>
          <span className="tone-critical">● Failed</span>
        </div>
      </div>
      {list.error && !list.data && <Notice tone="error" title="Couldn't load schedules">{list.error}</Notice>}
      {list.loading && !list.data ? (
        <LoadingPage label="Loading calendar" />
      ) : (
        <>
          <div className="cal" role="grid" aria-label={`Schedules in ${monthName}`}>
            <div role="row" style={{ display: "contents" }}>
              {DOW.map((d) => (
                <div key={d} className="dow" role="columnheader">
                  {d}
                </div>
              ))}
            </div>
            {Array.from({ length: cells.length / 7 }, (_, w) => (
              <div role="row" key={w} style={{ display: "contents" }}>
                {cells.slice(w * 7, w * 7 + 7).map((c) => {
                  const items = byDay.get(c.key) || [];
                  return (
                    <div key={c.key} role="gridcell" className={`day${c.inMonth ? "" : " out"}${c.key === today.date ? " today" : ""}`} aria-current={c.key === today.date ? "date" : undefined}>
                      <span className="dnum">
                        <span aria-hidden="true">{c.day}</span>
                        <span className="sr-only">
                          {CELL_DATE.format(new Date(`${c.key}T12:00:00Z`))}
                          {items.length ? `, ${items.length} schedule${items.length === 1 ? "" : "s"}` : ""}
                        </span>
                      </span>
                      {items.slice(0, 4).map((s) => (
                        <Link key={s.id} href={`/queue/${s.id}`} className="cal-item" title={`${s.title} — ${s.status_label}`}>
                          <span className={`dot tone-${s.status_tone}`} aria-hidden="true" />
                          <span className="num faint">{timeOnly(s.scheduled_at_utc, tz)}</span>
                          <span className="t">{s.title}</span>
                          <span className="sr-only">, {s.status_label}</span>
                        </Link>
                      ))}
                      {items.length > 4 && (
                        <Link className="faint" href="/queue" style={{ fontSize: 12 }}>
                          +{items.length - 4} more
                        </Link>
                      )}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
          <div className="agenda" aria-label={`Agenda for ${monthName}`}>
            {agenda.length ? (
              agenda.map((c) => (
                <section key={c.key} className="panel" style={{ padding: 14 }}>
                  <h3 style={{ margin: "0 0 8px", fontSize: 15 }}>{dateTime(byDay.get(c.key)![0].scheduled_at_utc, tz, { hour: undefined, minute: undefined, timeZoneName: undefined, weekday: "long" })}</h3>
                  <ul className="stack tight" style={{ listStyle: "none", margin: 0, padding: 0 }}>
                    {byDay.get(c.key)!.map((s) => (
                      <li key={s.id} className="row between">
                        <Link href={`/queue/${s.id}`}>
                          <span className="num faint">{timeOnly(s.scheduled_at_utc, tz)}</span> {s.title}
                        </Link>
                        <StatusBadge s={s} />
                      </li>
                    ))}
                  </ul>
                </section>
              ))
            ) : (
              <p className="muted">Nothing scheduled in {monthName}.</p>
            )}
          </div>
        </>
      )}
    </>
  );
}
