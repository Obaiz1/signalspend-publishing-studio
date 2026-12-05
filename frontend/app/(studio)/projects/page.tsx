"use client";

import { FolderPlus, Search } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { usePreviewUrl } from "@/components/media";
import { Empty, LoadingPage, Notice, PageHead } from "@/components/ui";
import { api, errorText } from "@/lib/api";
import { dateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useTimezone } from "@/lib/session";
import type { Project } from "@/lib/types";

function Cover({ id, name }: { id: string | null | undefined; name: string }) {
  const { url } = usePreviewUrl(id ? { id, state: "ready" } : null);
  if (!id) return <span className="faint">No photos yet</span>;
  if (!url) return <div className="skeleton" style={{ width: "100%", height: "100%" }} aria-hidden="true" />;
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={url} alt={`${name} cover photo`} loading="lazy" />;
}

export default function ProjectsPage() {
  const tz = useTimezone();
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const { data, error, loading, setData } = useApi<{ items: Project[]; next_cursor: string | null }>(`/projects?limit=24${query ? `&q=${encodeURIComponent(query)}` : ""}`);
  const [moreError, setMoreError] = useState("");

  return (
    <>
      <PageHead
        eyebrow="Create"
        title="Products & projects"
        actions={
          <Link className="btn primary" href="/projects/new">
            <FolderPlus size={16} aria-hidden="true" /> New project
          </Link>
        }
      >
        One project per product: details, multi-angle photos, the finished video and its schedules.
      </PageHead>
      <form
        role="search"
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          setQuery(q.trim());
        }}
      >
        <label htmlFor="q" className="sr-only">
          Search projects
        </label>
        <input id="q" className="input" style={{ maxWidth: 360 }} placeholder="Search by name, brand or category" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="btn" type="submit">
          <Search size={15} aria-hidden="true" /> Search
        </button>
        {query && (
          <button className="btn ghost" type="button" onClick={() => { setQ(""); setQuery(""); }}>
            Clear
          </button>
        )}
      </form>
      {loading && !data ? (
        <LoadingPage label="Loading projects" />
      ) : error && !data ? (
        <Notice tone="error" title="Couldn't load projects">{error}</Notice>
      ) : !data?.items.length ? (
        <Empty
          title={query ? "No matching projects" : "No projects yet"}
          action={
            !query && (
              <Link className="btn primary" href="/projects/new">
                Create your first project
              </Link>
            )
          }
        >
          {query ? "Try a different search." : "Start with the product details and a few photos from different angles."}
        </Empty>
      ) : (
        <>
          <ul className="media-grid" style={{ listStyle: "none", margin: 0, padding: 0 }}>
            {data.items.map((p) => (
              <li key={p.id} className="media-card">
                <Link href={`/projects/${p.id}`} style={{ textDecoration: "none" }}>
                  <div className="thumb">
                    <Cover id={p.cover_asset_id} name={p.name} />
                  </div>
                  <div className="meta">
                    <strong>{p.name}</strong>
                    <span className="faint">{[p.brand, p.category].filter(Boolean).join(" · ") || "No brand or category"}</span>
                    <span className="row" style={{ gap: 6 }}>
                      <span className="badge">{p.image_count ?? 0} photos</span>
                      <span className={`badge ${p.video_count ? "teal" : ""}`}>{p.video_count ?? 0} videos</span>
                    </span>
                    <span className="faint">Updated {dateTime(p.updated_at, tz, { hour: undefined, minute: undefined, timeZoneName: undefined })}</span>
                  </div>
                </Link>
              </li>
            ))}
          </ul>
          {data.next_cursor && (
            <div className="row">
              <button
                className="btn"
                type="button"
                onClick={async () => {
                  setMoreError("");
                  try {
                    const more = await api<{ items: Project[]; next_cursor: string | null }>(
                      `/projects?limit=24&cursor=${encodeURIComponent(data.next_cursor!)}${query ? `&q=${encodeURIComponent(query)}` : ""}`,
                    );
                    setData({ items: [...data.items, ...more.items], next_cursor: more.next_cursor });
                  } catch (e) {
                    setMoreError(errorText(e));
                  }
                }}
              >
                Load more
              </button>
              {moreError && <span className="field-error">{moreError}</span>}
            </div>
          )}
        </>
      )}
    </>
  );
}
