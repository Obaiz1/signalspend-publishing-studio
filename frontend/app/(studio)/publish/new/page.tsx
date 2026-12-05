"use client";

import { ArrowLeft, ArrowRight, Check, Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { AssetThumb, VideoPlayer } from "@/components/media";
import { VideoFacts } from "@/components/project-media";
import { SimBadge } from "@/components/status";
import { Empty, Field, LoadingPage, Notice, PageHead, Panel, describedBy } from "@/components/ui";
import { api, ApiError, newIdempotencyKey } from "@/lib/api";
import { dateTime, previewUtc, STRATEGY_LABEL, timezones, VISIBILITY_LABEL, zonedParts } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession, useTimezone } from "@/lib/session";
import type { ChannelList, Project, ProjectDetail, Schedule } from "@/lib/types";

const STEPS = ["Video", "Channel & time", "Details", "Review"];
const STEP_FIELDS: string[][] = [
  ["project_id", "video_id", "thumbnail_id"],
  ["connection_id", "local_time", "timezone", "target_visibility", "release_strategy", "fold"],
  ["title", "description", "tags", "category_id", "default_language", "made_for_kids", "contains_synthetic_media"],
  ["confirm_rights", "confirm_public", "demo_fault", "confirm_repeat"],
];
const utf8 = (s: string) => new TextEncoder().encode(s).length;
const splitTags = (s: string) =>
  s
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);

function defaultWhen(tz: string) {
  const d = new Date(Date.now() + 60 * 60 * 1000);
  d.setUTCMinutes(Math.ceil(d.getUTCMinutes() / 15) * 15, 0, 0);
  return zonedParts(d, tz);
}

function Choice({ name, checked, onChange, title, children }: { name: string; checked: boolean; onChange: () => void; title: React.ReactNode; children?: React.ReactNode }) {
  return (
    <label className="choice">
      <strong>
        <input type="radio" name={name} checked={checked} onChange={onChange} /> {title}
      </strong>
      {children}
    </label>
  );
}

function YesNo({ name, value, onChange, yes, no }: { name: string; value: boolean | null; onChange: (v: boolean) => void; yes: string; no: string }) {
  return (
    <div className="choices">
      <Choice name={name} checked={value === true} onChange={() => onChange(true)} title="Yes">
        {yes}
      </Choice>
      <Choice name={name} checked={value === false} onChange={() => onChange(false)} title="No">
        {no}
      </Choice>
    </div>
  );
}

const fieldsetStyle = { border: 0, padding: 0, margin: 0 } as const;

function Wizard() {
  const router = useRouter();
  const params = useSearchParams();
  const tz = useTimezone();
  const { meta } = useSession();
  const zones = useMemo(() => timezones(), []);
  const when = useMemo(() => defaultWhen(tz), [tz]);
  const [step, setStep] = useState(0);
  const [key, setKey] = useState(() => newIdempotencyKey());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [fields, setFields] = useState<Record<string, string>>({});
  const [needRepeat, setNeedRepeat] = useState(false);
  const [needFold, setNeedFold] = useState(false);
  const [f, setF] = useState({
    project_id: params.get("project") || "",
    video_id: params.get("video") || "",
    thumbnail_id: "",
    connection_id: "",
    date: when.date,
    time: when.time,
    timezone: tz,
    fold: null as 0 | 1 | null,
    target_visibility: "private" as "private" | "unlisted" | "public",
    release_strategy: "upload_at_time" as "upload_at_time" | "publish_at_time",
    title: "",
    description: "",
    tags: "",
    category_id: "22",
    default_language: "",
    made_for_kids: null as boolean | null,
    contains_synthetic_media: null as boolean | null,
    confirm_rights: false,
    confirm_public: false,
    confirm_repeat: false,
    demo_fault: "",
  });
  type Form = typeof f;
  const set = <K extends keyof Form>(k: K, v: Form[K]) => {
    setF((x) => ({ ...x, [k]: v }));
    setKey(newIdempotencyKey()); // changed content is a new request, never a replay of an earlier key
  };

  const projects = useApi<{ items: Project[] }>("/projects?limit=100");
  const detail = useApi<ProjectDetail>(f.project_id ? `/projects/${f.project_id}` : null);
  const channels = useApi<ChannelList>("/channels");
  const project = detail.data?.project;
  const videos = useMemo(() => (detail.data?.videos || []).filter((v) => v.state === "ready"), [detail.data]);
  const thumbs = (detail.data?.thumbnails || []).filter((t) => t.state === "ready");
  const video = videos.find((v) => v.id === f.video_id);
  const activeChannels = useMemo(() => (channels.data?.items || []).filter((c) => c.status === "active"), [channels.data]);
  const channel = activeChannels.find((c) => c.id === f.connection_id);

  // Prefill metadata from the product once, and pick obvious defaults.
  useEffect(() => {
    if (!project) return;
     
    setF((x) => ({
      ...x,
      title: x.title || project.name.slice(0, 100),
      description: x.description || project.description,
      tags: x.tags || project.keywords.join(", "),
    }));
  }, [project]);
  useEffect(() => {
    if (!f.video_id && videos.length === 1) {
       
      setF((x) => ({ ...x, video_id: videos[0].id }));
    }
  }, [videos, f.video_id]);
  useEffect(() => {
    if (!f.connection_id && activeChannels.length === 1) {
       
      setF((x) => ({ ...x, connection_id: activeChannels[0].id }));
    }
  }, [activeChannels, f.connection_id]);

  const utc = previewUtc(f.date, f.time, f.timezone);
  const lead = meta?.public_stage_lead_minutes ?? 30;
  const isNative = f.target_visibility === "public" && f.release_strategy === "publish_at_time";
  const uploadStart = utc && isNative ? new Date(utc.getTime() - lead * 60_000) : null;
  const tagChars = splitTags(f.tags).join(",").length;
  const descBytes = utf8(f.description);
  const stepErrors = (i: number) => STEP_FIELDS[i].filter((k) => fields[k]).length;

  function blocker(i: number): string {
    if (i === 0) return !f.project_id ? "Choose a project" : !f.video_id ? "Choose a verified video" : "";
    if (i === 1) return !f.connection_id ? "Choose a connected channel" : !f.date || !f.time ? "Choose a date and time" : "";
    if (i === 2) {
      if (!f.title.trim()) return "Enter a title";
      if (f.made_for_kids === null) return "Answer the made-for-kids question";
      if (f.contains_synthetic_media === null) return "Answer the altered-content question";
    }
    return "";
  }

  async function submit(approve: boolean) {
    setBusy(true);
    setError("");
    setFields({});
    const body = {
      project_id: f.project_id,
      video_id: f.video_id,
      thumbnail_id: f.thumbnail_id || null,
      connection_id: f.connection_id,
      title: f.title,
      description: f.description,
      tags: splitTags(f.tags),
      category_id: f.category_id,
      default_language: f.default_language.trim() || null,
      made_for_kids: f.made_for_kids,
      contains_synthetic_media: f.contains_synthetic_media,
      target_visibility: f.target_visibility,
      release_strategy: f.target_visibility === "public" ? f.release_strategy : "upload_at_time",
      local_time: `${f.date}T${f.time}`,
      timezone: f.timezone,
      fold: f.fold,
      approve,
      confirm_rights: f.confirm_rights,
      confirm_public: f.confirm_public,
      confirm_repeat: f.confirm_repeat,
      demo_fault: f.demo_fault || null,
    };
    try {
      const s = await api<Schedule>("/schedules", { method: "POST", body, headers: { "Idempotency-Key": key } });
      router.push(`/queue/${s.id}?created=1`);
    } catch (e) {
      if (e instanceof ApiError) {
        setFields(e.fieldErrors);
        if (e.code === "repeat_requires_confirmation") setNeedRepeat(true);
        if (e.code === "ambiguous_local_time") setNeedFold(true);
        if (e.code === "idempotency_key_reused") setKey(newIdempotencyKey());
        setError(e.message);
        const first = STEP_FIELDS.findIndex((group) => group.some((k) => e.fieldErrors[k]));
        if (first >= 0 && first < 3) setStep(first);
      } else setError("Scheduling failed.");
    } finally {
      setBusy(false);
    }
  }

  if (projects.loading || channels.loading) return <LoadingPage label="Loading your projects and channels" />;
  if (!projects.data?.items.length)
    return (
      <>
        <PageHead eyebrow="Publish" title="Schedule a video" />
        <Empty title="Create a project first" action={<Link className="btn primary" href="/projects/new">New project</Link>}>
          Schedules publish a verified video from one of your product projects.
        </Empty>
      </>
    );

  const advance = blocker(step);
  return (
    <>
      <PageHead eyebrow="Publish" title="Schedule a video">
        The background worker uploads at the scheduled time, so your browser can be closed. Every upload starts private and becomes visible only after YouTube confirms it.
      </PageHead>
      <ol className="stepper" aria-label="Progress">
        {STEPS.map((label, i) => (
          <li key={label} aria-current={step === i ? "step" : undefined} data-done={step > i}>
            <span className="step-dot" aria-hidden="true">
              {step > i ? <Check size={13} /> : i + 1}
            </span>
            {label}
            {stepErrors(i) > 0 && <span className="badge critical">{stepErrors(i)} to fix</span>}
          </li>
        ))}
      </ol>
      {error && (
        <Notice tone="error" title="Not scheduled yet">
          {error}
        </Notice>
      )}

      {step === 0 && (
        <Panel title="1. Choose the video">
          <div className="stack">
            <Field label="Project" htmlFor="project" error={fields.project_id}>
              <select
                id="project"
                className="select input"
                value={f.project_id}
                onChange={(e) => {
                  setF((x) => ({ ...x, project_id: e.target.value, video_id: "", thumbnail_id: "", title: "", description: "", tags: "" }));
                  setKey(newIdempotencyKey());
                }}
              >
                <option value="">Choose a project…</option>
                {projects.data.items.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </Field>
            {f.project_id && detail.loading && !detail.data && <LoadingPage label="Loading videos" />}
            {f.project_id && detail.data && !videos.length && (
              <Notice tone="warn" title="No verified video in this project">
                Upload the finished MP4 and wait for verification. <Link href={`/projects/${f.project_id}?tab=video`}>Open the project</Link>
              </Notice>
            )}
            {videos.length > 0 && (
              <fieldset className="stack tight" style={fieldsetStyle}>
                <legend className="field" style={{ marginBottom: 6 }}>
                  Video
                </legend>
                <div className="choices">
                  {videos.map((v) => (
                    <Choice key={v.id} name="video" checked={f.video_id === v.id} onChange={() => set("video_id", v.id)} title={v.original_filename}>
                      {v.width}×{v.height} · {Math.round((v.duration_ms || 0) / 1000)} s
                    </Choice>
                  ))}
                </div>
                {fields.video_id && <span className="field-error">{fields.video_id}</span>}
              </fieldset>
            )}
            {video && (
              <div className="grid cols-main-side" style={{ alignItems: "start" }}>
                <VideoPlayer asset={video} title={video.original_filename} />
                <VideoFacts v={video} />
              </div>
            )}
            {video && (
              <fieldset className="stack tight" style={fieldsetStyle}>
                <legend className="field" style={{ marginBottom: 6 }}>
                  Thumbnail
                </legend>
                <div className="choices">
                  <Choice name="thumb" checked={!f.thumbnail_id} onChange={() => set("thumbnail_id", "")} title="YouTube default">
                    YouTube picks a frame automatically.
                  </Choice>
                  {thumbs.map((t) => (
                    <Choice key={t.id} name="thumb" checked={f.thumbnail_id === t.id} onChange={() => set("thumbnail_id", t.id)} title={`Custom ${t.width}×${t.height}`}>
                      <span className="media-card" style={{ display: "block" }}>
                        <span className="thumb" style={{ aspectRatio: "16 / 9", display: "grid" }}>
                          <AssetThumb asset={t} alt="Custom thumbnail option" />
                        </span>
                      </span>
                    </Choice>
                  ))}
                </div>
                {fields.thumbnail_id && <span className="field-error">{fields.thumbnail_id}</span>}
                <span className="faint">
                  Add custom thumbnails in the project&apos;s <Link href={`/projects/${f.project_id}?tab=thumbnails`}>Thumbnails</Link> tab.
                </span>
              </fieldset>
            )}
          </div>
        </Panel>
      )}

      {step === 1 && (
        <Panel title="2. Channel, visibility and time">
          <div className="stack">
            {!activeChannels.length ? (
              <Notice tone="warn" title="No connected channel">
                <Link href="/channels">Connect a YouTube channel</Link> first, then come back.
              </Notice>
            ) : (
              <Field label="Channel" htmlFor="channel" error={fields.connection_id}>
                <select id="channel" className="select input" value={f.connection_id} onChange={(e) => set("connection_id", e.target.value)}>
                  <option value="">Choose a channel…</option>
                  {activeChannels.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.channel_title}
                    </option>
                  ))}
                </select>
              </Field>
            )}
            <fieldset className="stack tight" style={fieldsetStyle}>
              <legend className="field" style={{ marginBottom: 6 }}>
                Visibility after upload
              </legend>
              <div className="choices">
                {(["private", "unlisted", "public"] as const).map((v) => (
                  <Choice
                    key={v}
                    name="visibility"
                    checked={f.target_visibility === v}
                    onChange={() => {
                      setF((x) => ({ ...x, target_visibility: v, release_strategy: v === "public" ? x.release_strategy : "upload_at_time", confirm_public: false }));
                      setKey(newIdempotencyKey());
                    }}
                    title={VISIBILITY_LABEL[v]}
                  >
                    {v === "private" ? "Only you can see it." : v === "unlisted" ? "Anyone with the link." : "Everyone. Needs an extra confirmation."}
                  </Choice>
                ))}
              </div>
            </fieldset>
            {f.target_visibility === "public" && (
              <fieldset className="stack tight" style={fieldsetStyle}>
                <legend className="field" style={{ marginBottom: 6 }}>
                  How the public release happens
                </legend>
                <div className="choices">
                  <Choice name="strategy" checked={f.release_strategy === "upload_at_time"} onChange={() => set("release_strategy", "upload_at_time")} title={STRATEGY_LABEL.upload_at_time}>
                    Uploads privately at the time, then switches to public once processing is done. Goes live a little after the chosen time.
                  </Choice>
                  <Choice name="strategy" checked={f.release_strategy === "publish_at_time"} onChange={() => set("release_strategy", "publish_at_time")} title={STRATEGY_LABEL.publish_at_time}>
                    Uploads about {lead} minutes early and YouTube itself releases it at the exact time. Needs at least {lead} minutes of lead time.
                  </Choice>
                </div>
                {fields.release_strategy && <span className="field-error">{fields.release_strategy}</span>}
              </fieldset>
            )}
            <div className="form-grid">
              <Field label="Date" htmlFor="date" error={fields.local_time}>
                <input id="date" type="date" className="input" value={f.date} onChange={(e) => set("date", e.target.value)} aria-invalid={!!fields.local_time} aria-describedby={describedBy("date", fields.local_time)} />
              </Field>
              <Field label="Time" htmlFor="time">
                <input id="time" type="time" className="input" value={f.time} onChange={(e) => set("time", e.target.value)} />
              </Field>
              <Field label="Time zone" htmlFor="tz" error={fields.timezone}>
                <select id="tz" className="select input" value={f.timezone} onChange={(e) => set("timezone", e.target.value)}>
                  {zones.map((z) => (
                    <option key={z} value={z}>
                      {z}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            {meta?.worker?.schedule === "periodic" && (
              <Notice tone="info" title="Timing on this hosted demo">
                There is no always-on worker here: a scheduler wakes it about every {meta.worker.period_minutes} minutes, and sometimes later. Uploads
                start a few minutes after the chosen time, not on the minute.
              </Notice>
            )}
            {(needFold || fields.fold) && (
              <fieldset className="stack tight" style={fieldsetStyle}>
                <legend className="field">That time happens twice on this date (the clocks go back). Which one?</legend>
                <div className="choices">
                  <Choice name="fold" checked={f.fold === 0} onChange={() => set("fold", 0)} title="The first time">
                    Before the clocks change.
                  </Choice>
                  <Choice name="fold" checked={f.fold === 1} onChange={() => set("fold", 1)} title="The second time">
                    After the clocks change.
                  </Choice>
                </div>
              </fieldset>
            )}
            {utc && (
              <div className="notice info" role="status">
                <div>
                  <strong>
                    {isNative ? "Goes public" : "Upload starts"}: {dateTime(utc.toISOString(), f.timezone)}
                  </strong>
                  <div className="faint">
                    = {dateTime(utc.toISOString(), "UTC")}
                    {f.timezone !== tz && ` · ${dateTime(utc.toISOString(), tz)} in your profile zone`}
                    {uploadStart && ` · upload starts around ${dateTime(uploadStart.toISOString(), f.timezone)}`}
                  </div>
                  <div className="faint">Preview. The server confirms the exact instant, including daylight-saving changes.</div>
                </div>
              </div>
            )}
          </div>
        </Panel>
      )}

      {step === 2 && meta && (
        <Panel title="3. YouTube details">
          <div className="stack">
            <Field label="Title" htmlFor="title" error={fields.title} counter={<span className={`counter${f.title.length > 100 ? " over" : ""}`}>{f.title.length}/100</span>}>
              <input id="title" className="input" value={f.title} onChange={(e) => set("title", e.target.value)} aria-invalid={!!fields.title} aria-describedby={describedBy("title", fields.title)} />
            </Field>
            <Field label="Description" htmlFor="desc" error={fields.description} counter={<span className={`counter${descBytes > 5000 ? " over" : ""}`}>{descBytes}/5000 bytes</span>}>
              <textarea id="desc" className="input" rows={6} value={f.description} onChange={(e) => set("description", e.target.value)} aria-invalid={!!fields.description} aria-describedby={describedBy("desc", fields.description)} />
            </Field>
            <div className="form-grid">
              <Field label="Tags" htmlFor="tags" hint="Comma separated. Duplicates are removed." error={fields.tags} counter={<span className={`counter${tagChars > 500 ? " over" : ""}`}>{tagChars}/500</span>}>
                <input id="tags" className="input" value={f.tags} onChange={(e) => set("tags", e.target.value)} aria-describedby={describedBy("tags", fields.tags, true)} />
              </Field>
              <Field label="Category" htmlFor="cat" error={fields.category_id}>
                <select id="cat" className="select input" value={f.category_id} onChange={(e) => set("category_id", e.target.value)}>
                  {Object.entries(meta.categories).map(([id, name]) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Language (optional)" htmlFor="lang" hint="For example en, ur or en-GB." error={fields.default_language}>
                <input id="lang" className="input" value={f.default_language} onChange={(e) => set("default_language", e.target.value)} maxLength={16} aria-describedby={describedBy("lang", fields.default_language, true)} />
              </Field>
            </div>
            <fieldset className="stack tight" style={fieldsetStyle}>
              <legend className="field">Is this video made for kids? (required by YouTube and COPPA)</legend>
              <YesNo name="made_for_kids" value={f.made_for_kids} onChange={(v) => set("made_for_kids", v)} yes="Made primarily for children. Comments and personalised ads are turned off." no="Made for a general or adult audience." />
              {fields.made_for_kids && <span className="field-error">{fields.made_for_kids}</span>}
            </fieldset>
            <fieldset className="stack tight" style={fieldsetStyle}>
              <legend className="field">Does it contain realistic altered or synthetic (AI-generated) content?</legend>
              <YesNo
                name="synthetic"
                value={f.contains_synthetic_media}
                onChange={(v) => set("contains_synthetic_media", v)}
                yes="Realistic people, places or events that were generated or meaningfully altered. YouTube shows a label."
                no="No realistic synthetic content. Simple effects, animation or beauty filters don't count."
              />
              {fields.contains_synthetic_media && <span className="field-error">{fields.contains_synthetic_media}</span>}
            </fieldset>
          </div>
        </Panel>
      )}

      {step === 3 && (
        <Panel title="4. Review and confirm">
          <div className="stack">
            <dl className="review-list">
              <dt>Video</dt>
              <dd>
                {video?.original_filename} <span className="faint">from {project?.name}</span>
              </dd>
              <dt>Channel</dt>
              <dd className="row" style={{ gap: 6 }}>
                {channel?.channel_title} {channel?.simulated && <SimBadge />}
              </dd>
              <dt>When</dt>
              <dd>
                {utc ? dateTime(utc.toISOString(), f.timezone) : "—"} <span className="faint">({f.timezone})</span>
              </dd>
              <dt>Visibility</dt>
              <dd>
                {VISIBILITY_LABEL[f.target_visibility]}
                {f.target_visibility === "public" && <span className="faint"> · {STRATEGY_LABEL[f.release_strategy]}</span>}
              </dd>
              <dt>Title</dt>
              <dd>{f.title}</dd>
              <dt>Tags</dt>
              <dd>{splitTags(f.tags).join(", ") || "—"}</dd>
              <dt>Category</dt>
              <dd>{meta?.categories[f.category_id]}</dd>
              <dt>Thumbnail</dt>
              <dd>{f.thumbnail_id ? "Custom" : "YouTube default"}</dd>
              <dt>Made for kids</dt>
              <dd>{f.made_for_kids ? "Yes" : "No"}</dd>
              <dt>Altered or synthetic content</dt>
              <dd>{f.contains_synthetic_media ? "Yes, disclosed to YouTube" : "No"}</dd>
            </dl>
            <label className="check">
              <input type="checkbox" checked={f.confirm_rights} onChange={(e) => set("confirm_rights", e.target.checked)} />
              <span>I own or have permission to use everything in this video (footage, images, music and voices), and the details above are accurate.</span>
            </label>
            {fields.confirm_rights && <span className="field-error">{fields.confirm_rights}</span>}
            {f.target_visibility === "public" && (
              <>
                <label className="check">
                  <input type="checkbox" checked={f.confirm_public} onChange={(e) => set("confirm_public", e.target.checked)} />
                  <span>
                    I want this video to become <strong>public</strong> on {channel?.channel_title || "the channel"} at the scheduled time.
                  </span>
                </label>
                {fields.confirm_public && <span className="field-error">{fields.confirm_public}</span>}
              </>
            )}
            {needRepeat && (
              <Notice tone="warn" title="This video is already scheduled to this channel">
                <label className="check" style={{ marginTop: 6 }}>
                  <input type="checkbox" checked={f.confirm_repeat} onChange={(e) => set("confirm_repeat", e.target.checked)} /> Yes, upload it again as a separate video
                </label>
              </Notice>
            )}
            {meta?.simulated && Object.keys(meta.demo_faults).length > 0 && (
              <details className="disclose">
                <summary>Demo: simulate a problem</summary>
                <div className="field" style={{ marginTop: 8 }}>
                  <label htmlFor="fault">Simulated YouTube behaviour</label>
                  <select id="fault" className="select input" value={f.demo_fault} onChange={(e) => set("demo_fault", e.target.value)}>
                    <option value="">Everything works</option>
                    {Object.entries(meta.demo_faults).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </div>
              </details>
            )}
            <p className="faint" style={{ margin: 0 }}>
              “Save as draft” keeps everything without queueing an upload. Nothing reaches YouTube until a schedule is approved.
            </p>
          </div>
        </Panel>
      )}

      <div className="row between">
        <button className="btn" type="button" onClick={() => setStep((s) => Math.max(0, s - 1))} disabled={step === 0 || busy}>
          <ArrowLeft size={15} aria-hidden="true" /> Back
        </button>
        {step < 3 ? (
          <div className="row">
            {advance && <span className="faint">{advance}</span>}
            <button className="btn primary" type="button" disabled={!!advance} onClick={() => setStep((s) => s + 1)}>
              Next <ArrowRight size={15} aria-hidden="true" />
            </button>
          </div>
        ) : (
          <div className="row">
            <button className="btn" type="button" disabled={busy} onClick={() => submit(false)}>
              Save as draft
            </button>
            <button className="btn primary" type="button" disabled={busy || !f.confirm_rights || (f.target_visibility === "public" && !f.confirm_public)} onClick={() => submit(true)}>
              {busy && <Loader2 size={16} className="spin" aria-hidden="true" />} Schedule upload
            </button>
          </div>
        )}
      </div>
    </>
  );
}

export default function PublishNewPage() {
  return (
    <Suspense fallback={<LoadingPage label="Loading" />}>
      <Wizard />
    </Suspense>
  );
}
