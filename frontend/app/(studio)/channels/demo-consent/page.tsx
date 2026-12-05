"use client";

import { FlaskConical, ShieldCheck } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { LoadingPage, Notice, Panel } from "@/components/ui";
import { API } from "@/lib/api";
import { useSession } from "@/lib/session";

const CHANNELS = [
  { key: "product-lab", title: "Demo Product Lab", handle: "@sim-product-lab" },
  { key: "studio-two", title: "Demo Studio Two", handle: "@sim-studio-two" },
];
const TEST_CASES = [
  { key: "partial", label: "Grant only some permissions (shows the partial-permission error)" },
  { key: "norefresh", label: "Grant without offline access (shows the missing refresh-token error)" },
];

function rand() {
  const a = new Uint8Array(6);
  crypto.getRandomValues(a);
  return Array.from(a, (b) => b.toString(16).padStart(2, "0")).join("");
}

function Consent() {
  const params = useSearchParams();
  const { meta } = useSession();
  const state = params.get("state") || "";
  const [choice, setChoice] = useState("product-lab");
  if (!meta) return <LoadingPage label="Loading" />;
  if (!meta.simulated) return <Notice tone="error" title="Not available">The simulated consent screen only exists in demo mode.</Notice>;
  if (!state) return <Notice tone="error" title="Missing sign-in state">Start the connection from the Channels page.</Notice>;
  const callback = (q: Record<string, string>) => `${API}/channels/youtube/callback?${new URLSearchParams({ state, ...q })}`;

  return (
    <div style={{ maxWidth: 620, width: "100%", margin: "0 auto" }} className="stack">
      <div className="sim-banner" role="note">
        <FlaskConical size={16} aria-hidden="true" /> <strong>SIMULATED consent screen.</strong> In live mode this step happens on accounts.google.com. Nothing here contacts Google.
      </div>
      <Panel title="SignalSpend Publishing Studio wants to access your YouTube account">
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            window.location.assign(callback({ code: `sim-code.${choice}.${rand()}` }));
          }}
        >
          <div className="notice info">
            <ShieldCheck size={17} color="var(--peri)" aria-hidden="true" />
            <div>
              <strong>See, edit and upload videos on your YouTube channel</strong>
              <div className="faint">Scope: youtube.force-ssl — used only for the uploads you schedule.</div>
            </div>
          </div>
          <fieldset className="stack tight" style={{ border: 0, padding: 0, margin: 0 }}>
            <legend style={{ fontWeight: 700, marginBottom: 8 }}>Choose a channel</legend>
            <div className="choices">
              {CHANNELS.map((c) => (
                <label key={c.key} className="choice">
                  <strong>
                    <input type="radio" name="channel" value={c.key} checked={choice === c.key} onChange={() => setChoice(c.key)} /> {c.title}
                  </strong>
                  {c.handle} · simulated
                </label>
              ))}
            </div>
            <details className="disclose" style={{ marginTop: 6 }}>
              <summary>Error-handling test cases</summary>
              <div className="stack tight" style={{ marginTop: 8 }}>
                {TEST_CASES.map((t) => (
                  <label key={t.key} className="check">
                    <input type="radio" name="channel" value={t.key} checked={choice === t.key} onChange={() => setChoice(t.key)} /> {t.label}
                  </label>
                ))}
              </div>
            </details>
          </fieldset>
          <div className="btn-row" style={{ justifyContent: "flex-end" }}>
            <a className="btn ghost" href={callback({ error: "access_denied" })}>
              Deny
            </a>
            <button className="btn primary" type="submit">
              Allow
            </button>
          </div>
        </form>
      </Panel>
    </div>
  );
}

export default function DemoConsentPage() {
  return (
    <Suspense fallback={<LoadingPage label="Loading" />}>
      <Consent />
    </Suspense>
  );
}
