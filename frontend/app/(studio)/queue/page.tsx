"use client";

import { Send } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo } from "react";
import { SimBadge, StatusBadge } from "@/components/status";
import { Empty, LoadingPage, Notice, PageHead, Segmented } from "@/components/ui";
import { dateTime, relative, VISIBILITY_LABEL } from "@/lib/format";
import { useApi, useNow } from "@/lib/hooks";
import { useTimezone } from "@/lib/session";
import type { Group, Schedule } from "@/lib/types";

type Filter = "all" | Group;
const GROUPS: { value: Filter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "scheduled", label: "Scheduled" },
  { value: "pending", label: "In progress" },
  { value: "success", label: "Successful" },
  { value: "failed", label: "Failed" },
  { value: "draft", label: "Drafts" },
  { value: "cancelled", label: "Cancelled" },
];

function QueueView() {
  const params = useSearchParams();
  const router = useRouter();
  const tz = useTimezone();
  const now = useNow();
  const group = (params.get("group") as Filter) || "all";
  const list = useApi<{ items: Schedule[]; server_time: string }>("/schedules?limit=500", {
    poll: (d) => (d?.items.some((s) => s.status_group === "pending" || s.status_group === "scheduled") ? 5000 : 30000),
  });
  const counts = useMemo(() => {
    const c: Record<string, number> = { all: 0 };
    for (const s of list.data?.items || []) {
      c.all++;
      c[s.status_group] = (c[s.status_group] || 0) + 1;
    }
    return c;
  }, [list.data]);
  const items = (list.data?.items || []).filter((s) => group === "all" || s.status_group === group);
  const sorted = group === "success" || group === "failed" || group === "cancelled" ? [...items].reverse() : items;

  return (
    <>
      <PageHead
        eyebrow="Publish"
        title="Publishing queue"
        actions={
          <Link className="btn primary" href="/publish/new">
            <Send size={16} aria-hidden="true" /> Schedule a video
          </Link>
        }
      >
        Every schedule and its live status. Times in <strong>{tz}</strong>. Open a row to edit, cancel, retry or see the full timeline.
      </PageHead>
      <Segmented
        label="Filter by status"
        value={group}
        onChange={(g) => router.replace(g === "all" ? "/queue" : `/queue?group=${g}`, { scroll: false })}
        options={GROUPS.map((g) => ({ ...g, count: counts[g.value] || 0 }))}
      />
      {list.loading && !list.data ? (
        <LoadingPage label="Loading the queue" />
      ) : list.error && !list.data ? (
        <Notice tone="error" title="Couldn't load the queue">{list.error}</Notice>
      ) : !sorted.length ? (
        <Empty title={group === "all" ? "Nothing in the queue yet" : "Nothing with this status"} action={group === "all" && <Link className="btn primary" href="/publish/new">Schedule a video</Link>}>
          {group === "all" ? "Schedules you create appear here with their live status." : "Choose another filter to see more."}
        </Empty>
      ) : (
        <div className="table-wrap">
          <table className="data">
            <caption className="sr-only">Schedules{group !== "all" ? ` with status ${group}` : ""}</caption>
            <thead>
              <tr>
                <th scope="col">Title</th>
                <th scope="col">Scheduled for</th>
                <th scope="col">Channel</th>
                <th scope="col">Visibility</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((s) => (
                <tr key={s.id}>
                  <td style={{ whiteSpace: "normal", minWidth: 220 }}>
                    <Link href={`/queue/${s.id}`} style={{ fontWeight: 700 }}>
                      {s.title}
                    </Link>
                    <div className="faint">{s.project_name}</div>
                  </td>
                  <td className="num">
                    {dateTime(s.scheduled_at_utc, tz)}
                    <div className="faint">{relative(s.scheduled_at_utc, now)}</div>
                  </td>
                  <td>
                    <span className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
                      {s.channel_title}
                      {s.simulated && <SimBadge label="Sim" />}
                    </span>
                  </td>
                  <td>{VISIBILITY_LABEL[s.target_visibility]}</td>
                  <td>
                    <StatusBadge s={s} />
                    {s.review_reason && <div className="faint">Action needed</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

export default function QueuePage() {
  return (
    <Suspense fallback={<LoadingPage label="Loading the queue" />}>
      <QueueView />
    </Suspense>
  );
}
