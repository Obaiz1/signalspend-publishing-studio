"use client";

import { Loader2 } from "lucide-react";
import { useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { timezones, VISIBILITY_LABEL } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import type { ProjectDetail, Schedule } from "@/lib/types";
import { Field, Notice, describedBy } from "./ui";

const splitTags = (s: string) =>
  s
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);

/**
 * Edits a schedule. Before upload ("local") everything can change. After a native release has been armed
 * on YouTube ("remote") only the title, description, tags, category and release time can change; YouTube
 * must confirm the change before it is shown as applied.
 */
export function ScheduleEditor({ s, remote, onSaved, onCancel }: { s: Schedule; remote: boolean; onSaved: (n: Schedule) => void; onCancel: () => void }) {
  const { meta } = useSession();
  const zones = useMemo(() => timezones(), []);
  const project = useApi<ProjectDetail>(remote ? null : `/projects/${s.project_id}`);
  const [date, time] = s.local_time.split("T");
  const [f, setF] = useState({
    title: s.title,
    description: s.description,
    tags: s.tags.join(", "),
    category_id: s.category_id,
    date,
    time: time?.slice(0, 5) || "",
    timezone: s.timezone,
    target_visibility: s.target_visibility,
    release_strategy: s.release_strategy,
    made_for_kids: s.made_for_kids,
    contains_synthetic_media: s.contains_synthetic_media,
    video_id: s.video_id,
    thumbnail_id: s.thumbnail_id || "",
    confirm_public: false,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [fields, setFields] = useState<Record<string, string>>({});
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((x) => ({ ...x, [k]: v }));
  const videos = (project.data?.videos || []).filter((v) => v.state === "ready");
  const thumbs = (project.data?.thumbnails || []).filter((t) => t.state === "ready");
  const becomingPublic = f.target_visibility === "public" && s.target_visibility !== "public";

  async function save() {
    setBusy(true);
    setError("");
    setFields({});
    const body: Record<string, unknown> = { version: s.version };
    const tags = splitTags(f.tags);
    if (f.title !== s.title) body.title = f.title;
    if (f.description !== s.description) body.description = f.description;
    if (tags.join("\u0000") !== s.tags.join("\u0000")) body.tags = tags;
    if (f.category_id !== s.category_id) body.category_id = f.category_id;
    if (`${f.date}T${f.time}` !== s.local_time.slice(0, 16) || f.timezone !== s.timezone) {
      body.local_time = `${f.date}T${f.time}`;
      body.timezone = f.timezone;
    }
    if (!remote) {
      if (f.target_visibility !== s.target_visibility) body.target_visibility = f.target_visibility;
      const strategy = f.target_visibility === "public" ? f.release_strategy : "upload_at_time";
      if (strategy !== s.release_strategy) body.release_strategy = strategy;
      if (f.made_for_kids !== s.made_for_kids) body.made_for_kids = f.made_for_kids;
      if (f.contains_synthetic_media !== s.contains_synthetic_media) body.contains_synthetic_media = f.contains_synthetic_media;
      if (f.video_id !== s.video_id) body.video_id = f.video_id;
      if ((f.thumbnail_id || null) !== s.thumbnail_id) body.thumbnail_id = f.thumbnail_id || null;
      if (becomingPublic) body.confirm_public = f.confirm_public;
    }
    if (Object.keys(body).length === 1) {
      onCancel();
      setBusy(false);
      return;
    }
    try {
      const n = await api<Schedule>(`/schedules/${s.id}`, { method: "PATCH", body });
      onSaved(n);
    } catch (e) {
      if (e instanceof ApiError) {
        setFields(e.fieldErrors);
        setError(e.code === "version_conflict" ? "This schedule changed since you opened it (the worker may have started). Close and reopen the editor." : e.message);
      } else setError("Saving failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="stack"
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      {remote && (
        <Notice tone="info">
          This video is already on YouTube with a scheduled release. Changes are sent to YouTube and shown as applied only after YouTube confirms them.
        </Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      <Field label="Title" htmlFor="e-title" error={fields.title} counter={<span className={`counter${f.title.length > 100 ? " over" : ""}`}>{f.title.length}/100</span>}>
        <input id="e-title" className="input" value={f.title} onChange={(e) => set("title", e.target.value)} aria-invalid={!!fields.title} aria-describedby={describedBy("e-title", fields.title)} />
      </Field>
      <Field label="Description" htmlFor="e-desc" error={fields.description}>
        <textarea id="e-desc" className="input" rows={4} value={f.description} onChange={(e) => set("description", e.target.value)} />
      </Field>
      <div className="form-grid">
        <Field label="Tags" htmlFor="e-tags" hint="Comma separated." error={fields.tags}>
          <input id="e-tags" className="input" value={f.tags} onChange={(e) => set("tags", e.target.value)} />
        </Field>
        <Field label="Category" htmlFor="e-cat" error={fields.category_id}>
          <select id="e-cat" className="select input" value={f.category_id} onChange={(e) => set("category_id", e.target.value)}>
            {Object.entries(meta?.categories || {}).map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <div className="form-grid">
        <Field label={remote ? "Release date" : "Date"} htmlFor="e-date" error={fields.local_time}>
          <input id="e-date" type="date" className="input" value={f.date} onChange={(e) => set("date", e.target.value)} aria-describedby={describedBy("e-date", fields.local_time)} />
        </Field>
        <Field label="Time" htmlFor="e-time">
          <input id="e-time" type="time" className="input" value={f.time} onChange={(e) => set("time", e.target.value)} />
        </Field>
        <Field label="Time zone" htmlFor="e-tz" error={fields.timezone}>
          <select id="e-tz" className="select input" value={f.timezone} onChange={(e) => set("timezone", e.target.value)}>
            {zones.map((z) => (
              <option key={z} value={z}>
                {z}
              </option>
            ))}
          </select>
        </Field>
      </div>
      {!remote && (
        <>
          <div className="form-grid">
            <Field label="Visibility" htmlFor="e-vis" error={fields.target_visibility}>
              <select id="e-vis" className="select input" value={f.target_visibility} onChange={(e) => set("target_visibility", e.target.value as typeof f.target_visibility)}>
                {(["private", "unlisted", "public"] as const).map((v) => (
                  <option key={v} value={v}>
                    {VISIBILITY_LABEL[v]}
                  </option>
                ))}
              </select>
            </Field>
            {f.target_visibility === "public" && (
              <Field label="Release" htmlFor="e-strat" error={fields.release_strategy}>
                <select id="e-strat" className="select input" value={f.release_strategy} onChange={(e) => set("release_strategy", e.target.value as typeof f.release_strategy)}>
                  <option value="upload_at_time">Upload at the time</option>
                  <option value="publish_at_time">YouTube releases at the time</option>
                </select>
              </Field>
            )}
            <Field label="Video" htmlFor="e-video" error={fields.video_id}>
              <select id="e-video" className="select input" value={f.video_id} onChange={(e) => set("video_id", e.target.value)}>
                {!videos.some((v) => v.id === f.video_id) && <option value={f.video_id}>{s.video_filename || "Current video"}</option>}
                {videos.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.original_filename}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Thumbnail" htmlFor="e-thumb" error={fields.thumbnail_id}>
              <select id="e-thumb" className="select input" value={f.thumbnail_id} onChange={(e) => set("thumbnail_id", e.target.value)}>
                <option value="">YouTube default</option>
                {thumbs.map((t) => (
                  <option key={t.id} value={t.id}>
                    Custom {t.width}×{t.height} ({t.original_filename})
                  </option>
                ))}
              </select>
            </Field>
          </div>
          <div className="row">
            <label className="check">
              <input type="checkbox" checked={f.made_for_kids} onChange={(e) => set("made_for_kids", e.target.checked)} /> Made for kids
            </label>
            <label className="check">
              <input type="checkbox" checked={f.contains_synthetic_media} onChange={(e) => set("contains_synthetic_media", e.target.checked)} /> Contains realistic altered or synthetic content
            </label>
          </div>
          {becomingPublic && (
            <label className="check">
              <input type="checkbox" checked={f.confirm_public} onChange={(e) => set("confirm_public", e.target.checked)} />
              <span>
                I want this video to become <strong>public</strong> at the scheduled time.
              </span>
            </label>
          )}
          {fields.confirm_public && <span className="field-error">{fields.confirm_public}</span>}
        </>
      )}
      <div className="btn-row" style={{ justifyContent: "flex-end" }}>
        <button className="btn ghost" type="button" onClick={onCancel} disabled={busy}>
          Close without saving
        </button>
        <button className="btn primary" type="submit" disabled={busy}>
          {busy && <Loader2 size={15} className="spin" aria-hidden="true" />} {remote ? "Send change to YouTube" : "Save changes"}
        </button>
      </div>
    </form>
  );
}
