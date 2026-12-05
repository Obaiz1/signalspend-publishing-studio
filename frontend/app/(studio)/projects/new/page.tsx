"use client";

import { ArrowRight, Check } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { BriefPanel, ImageManager, VideoManager } from "@/components/project-media";
import { ProjectForm } from "@/components/project-form";
import { LoadingPage, Notice, PageHead, Panel } from "@/components/ui";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import type { ProjectDetail } from "@/lib/types";

const STEPS = ["Product details", "Photos", "Video", "Done"];

function Wizard() {
  const router = useRouter();
  const params = useSearchParams();
  const { meta } = useSession();
  const id = params.get("id");
  const step = Math.min(Math.max(Number(params.get("step") || (id ? 2 : 1)), 1), 4);
  const go = (n: number, pid = id) => router.replace(`/projects/new?id=${pid}&step=${n}`);
  const detail = useApi<ProjectDetail>(id ? `/projects/${id}` : null, {
    poll: (d) => (d?.videos.some((v) => v.state === "verifying" || v.state === "uploaded") ? 2500 : false),
  });
  const d = detail.data;
  const reload = () => void detail.reload();
  const readyVideo = d?.videos.find((v) => v.state === "ready");

  return (
    <>
      <PageHead eyebrow="Create" title="New product project">
        Four short steps. You can leave at any point — everything saved so far stays in the project.
      </PageHead>
      <ol className="stepper" aria-label="Progress">
        {STEPS.map((label, i) => (
          <li key={label} aria-current={step === i + 1 ? "step" : undefined} data-done={step > i + 1}>
            <span className="step-dot" aria-hidden="true">
              {step > i + 1 ? <Check size={13} /> : i + 1}
            </span>
            {label}
            {step > i + 1 && <span className="sr-only"> (completed)</span>}
          </li>
        ))}
      </ol>
      {step === 1 && (
        <Panel title="1. Product details" description="Used for your records and to build the external video brief.">
          <ProjectForm submitLabel="Save and add photos" onSaved={(p) => go(2, p.id)} />
        </Panel>
      )}
      {step > 1 && !d && (detail.error ? <Notice tone="error" title="Couldn't load the project">{detail.error}</Notice> : <LoadingPage label="Loading project" />)}
      {step === 2 && d && meta && (
        <Panel
          title="2. Multi-angle product photos"
          description="Front, back, sides, top, close-up and in-use shots give the video tool (and your editor) everything they need."
          actions={
            <button className="btn primary" type="button" onClick={() => go(3)}>
              Continue <ArrowRight size={15} aria-hidden="true" />
            </button>
          }
        >
          <ImageManager projectId={d.project.id} images={d.images} angles={meta.angles} maxBytes={meta.limits.image_bytes} maxCount={meta.limits.images_per_project} onChange={reload} />
        </Panel>
      )}
      {step === 3 && d && meta && (
        <div className="grid cols-2" style={{ alignItems: "start" }}>
          <Panel title="3a. Hand off video generation" description="Copy this brief into your external video tool.">
            <BriefPanel projectId={d.project.id} />
          </Panel>
          <Panel
            title="3b. Upload the finished video"
            description="The MP4 is verified on the server before it can be scheduled."
            actions={
              <button className="btn primary" type="button" onClick={() => go(4)} disabled={!d.videos.length}>
                Continue <ArrowRight size={15} aria-hidden="true" />
              </button>
            }
          >
            <VideoManager projectId={d.project.id} videos={d.videos} maxBytes={meta.limits.video_bytes} onChange={reload} />
            {!d.videos.length && (
              <p className="faint" style={{ margin: "10px 0 0" }}>
                No video yet? <button className="btn ghost sm" type="button" onClick={() => go(4)}>Skip for now</button>
              </p>
            )}
          </Panel>
        </div>
      )}
      {step === 4 && d && (
        <Panel title="4. All set">
          <div className="stack">
            <Notice tone="ok" title={`“${d.project.name}” is ready`}>
              {d.images.length} photo{d.images.length === 1 ? "" : "s"} and {d.videos.length} video{d.videos.length === 1 ? "" : "s"} saved.
              {readyVideo ? " The video is verified and can be scheduled." : d.videos.length ? " The video is still being verified." : " Upload the finished video whenever it's ready."}
            </Notice>
            <div className="btn-row">
              {readyVideo && (
                <Link className="btn primary" href={`/publish/new?project=${d.project.id}&video=${readyVideo.id}`}>
                  Schedule this video
                </Link>
              )}
              <Link className="btn" href={`/projects/${d.project.id}`}>
                Open the project
              </Link>
              <Link className="btn ghost" href="/projects">
                All projects
              </Link>
            </div>
          </div>
        </Panel>
      )}
    </>
  );
}

export default function NewProjectPage() {
  return (
    <Suspense fallback={<LoadingPage label="Loading" />}>
      <Wizard />
    </Suspense>
  );
}
