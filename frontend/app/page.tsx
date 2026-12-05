"use client";

import { ArrowRight, CalendarClock, FolderKanban, ShieldCheck, Tv, UploadCloud, Wand2 } from "lucide-react";
import Link from "next/link";
import { Brand, ThemeToggle } from "@/components/shell";
import { SimBadge } from "@/components/status";
import { storagePlace } from "@/lib/format";
import { useSession } from "@/lib/session";

const STEPS = [
  { icon: FolderKanban, title: "Organise the product", text: "Create a project with details and multi-angle photos (front, back, sides, detail, in use)." },
  { icon: Wand2, title: "Hand off video generation", text: "Copy a ready-made brief into the external video tool you already use. No AI provider is bundled or paid for here." },
  { icon: UploadCloud, title: "Upload the finished MP4", text: "Files go straight to private storage, are verified on the server and previewed before anything is scheduled." },
  { icon: Tv, title: "Connect YouTube", text: "Google OAuth with a single upload scope; tokens are encrypted at rest and can be revoked any time." },
  { icon: CalendarClock, title: "Schedule with honest metadata", text: "Title, description, tags, thumbnail, visibility, made-for-kids and AI-content disclosure — in your time zone." },
  { icon: ShieldCheck, title: "Close the browser", text: "A background worker uploads at the scheduled time, resumes interrupted uploads and reports exactly what YouTube confirmed." },
];

export default function Landing() {
  const { user, meta } = useSession();
  return (
    <>
      <header className="public-top">
        <Brand />
        <div className="row">
          {meta?.simulated && <SimBadge label="Demo mode" />}
          <ThemeToggle />
          {user ? (
            <Link className="btn primary sm" href="/dashboard">
              Open dashboard <ArrowRight size={15} aria-hidden="true" />
            </Link>
          ) : (
            <>
              <Link className="btn ghost sm" href="/login">
                Sign in
              </Link>
              <Link className="btn primary sm" href="/register">
                Create account
              </Link>
            </>
          )}
        </div>
      </header>
      <main className="public-main" id="main" tabIndex={-1}>
        <section className="hero">
          <div className="eyebrow">SignalSpend AI · Project 4</div>
          <h1>Product videos, scheduled to YouTube — even with your browser closed.</h1>
          <p>
            Keep product photos and details in one place, hand video generation off to the tool you prefer, then schedule verified uploads with
            clear status tracking from <em>scheduled</em> to <em>published</em>.
          </p>
          <div className="btn-row" style={{ marginTop: 22 }}>
            <Link className="btn primary" href={user ? "/dashboard" : "/register"}>
              {user ? "Go to the dashboard" : "Start free in demo mode"} <ArrowRight size={16} aria-hidden="true" />
            </Link>
            <Link className="btn" href="/help">
              How publishing works
            </Link>
          </div>
          {meta?.simulated && (
            <p className="faint" style={{ marginTop: 16 }}>
              This server runs in <strong>demo mode</strong>: YouTube is simulated and media stays in {storagePlace(meta)}. Nothing is
              uploaded to a real channel.
            </p>
          )}
        </section>
        <section aria-labelledby="how" className="stack">
          <h2 id="how" className="section">
            How it works
          </h2>
          <ol className="landing-grid" style={{ listStyle: "none", margin: 0, padding: 0 }}>
            {STEPS.map(({ icon: Icon, title, text }, i) => (
              <li key={title} className="panel path-card">
                <div className="row">
                  <span className="step-dot" aria-hidden="true">
                    {i + 1}
                  </span>
                  <Icon size={18} color="var(--teal)" aria-hidden="true" />
                </div>
                <h3>{title}</h3>
                <p>{text}</p>
              </li>
            ))}
          </ol>
        </section>
      </main>
    </>
  );
}
