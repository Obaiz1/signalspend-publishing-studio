"use client";

import { Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { Field, Notice, PageHead, Panel, describedBy } from "@/components/ui";
import { api, ApiError, errorText } from "@/lib/api";
import { dateTime, storagePlace, timezones } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { User } from "@/lib/types";

function Profile({ user }: { user: User }) {
  const { setUser } = useSession();
  const zones = useMemo(() => timezones(), []);
  const [name, setName] = useState(user.display_name);
  const [tz, setTz] = useState(user.timezone);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  return (
    <Panel title="Profile" description={`Signed in as ${user.email} · member since ${dateTime(user.created_at, user.timezone, { hour: undefined, minute: undefined, timeZoneName: undefined })}`}>
      <form
        className="stack"
        noValidate
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setMsg(null);
          setFields({});
          try {
            const u = await api<User>("/auth/profile", { method: "PATCH", body: { display_name: name, timezone: tz } });
            setUser(u);
            setMsg({ tone: "ok", text: "Profile saved. Existing schedules keep their own time zone." });
          } catch (err) {
            if (err instanceof ApiError) setFields(err.fieldErrors);
            setMsg({ tone: "error", text: errorText(err) });
          } finally {
            setBusy(false);
          }
        }}
      >
        {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
        <div className="form-grid">
          <Field label="Display name" htmlFor="s-name" error={fields.display_name}>
            <input id="s-name" className="input" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} aria-describedby={describedBy("s-name", fields.display_name)} />
          </Field>
          <Field label="Time zone" htmlFor="s-tz" hint="Used to enter and display schedules." error={fields.timezone}>
            <select id="s-tz" className="select input" value={tz} onChange={(e) => setTz(e.target.value)} aria-describedby={describedBy("s-tz", fields.timezone, true)}>
              {zones.map((z) => (
                <option key={z} value={z}>
                  {z}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <div className="btn-row">
          <button className="btn primary" type="submit" disabled={busy}>
            {busy && <Loader2 size={15} className="spin" aria-hidden="true" />} Save profile
          </button>
        </div>
      </form>
    </Panel>
  );
}

function Password() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  return (
    <Panel title="Password" description="Changing it signs out your other sessions.">
      <form
        className="stack"
        noValidate
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setMsg(null);
          setFields({});
          try {
            await api("/auth/password", { method: "POST", body: { current_password: current, new_password: next } });
            setCurrent("");
            setNext("");
            setMsg({ tone: "ok", text: "Password changed. Other sessions were signed out." });
          } catch (err) {
            if (err instanceof ApiError) setFields(err.fieldErrors);
            setMsg({ tone: "error", text: errorText(err) });
          } finally {
            setBusy(false);
          }
        }}
      >
        {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
        <div className="form-grid">
          <Field label="Current password" htmlFor="p-cur" error={fields.current_password}>
            <input id="p-cur" type="password" className="input" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
          </Field>
          <Field label="New password" htmlFor="p-new" hint="At least 10 characters." error={fields.new_password}>
            <input id="p-new" type="password" className="input" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} aria-describedby={describedBy("p-new", fields.new_password, true)} />
          </Field>
        </div>
        <div className="btn-row">
          <button className="btn" type="submit" disabled={busy || !current || next.length < 10}>
            Change password
          </button>
        </div>
      </form>
    </Panel>
  );
}

function DeleteAccount() {
  const router = useRouter();
  const { signOut } = useSession();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <Panel title="Delete account" description="Permanent. Use this to remove everything this app stores about you.">
      <form
        className="stack"
        noValidate
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError("");
          try {
            await api("/auth/account", { method: "DELETE", body: { password, confirm } });
            await signOut().catch(() => undefined);
            router.replace("/login?deleted=1");
          } catch (err) {
            setError(errorText(err));
          } finally {
            setBusy(false);
          }
        }}
      >
        <Notice tone="warn">
          You are signed out immediately. A background job then cancels pending schedules, removes releases still scheduled on YouTube, revokes and erases
          channel tokens, and deletes your projects, media and history. Videos already published on YouTube are not deleted — manage them in YouTube Studio.
        </Notice>
        {error && <Notice tone="error">{error}</Notice>}
        <div className="form-grid">
          <Field label="Password" htmlFor="d-pass">
            <input id="d-pass" type="password" className="input" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </Field>
          <Field label='Type "DELETE MY ACCOUNT"' htmlFor="d-confirm">
            <input id="d-confirm" className="input" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" />
          </Field>
        </div>
        <div className="btn-row">
          <button className="btn danger" type="submit" disabled={busy || !password || confirm !== "DELETE MY ACCOUNT"}>
            {busy && <Loader2 size={15} className="spin" aria-hidden="true" />} Delete my account
          </button>
        </div>
      </form>
    </Panel>
  );
}

export default function SettingsPage() {
  const { user, meta } = useSession();
  if (!user) return null;
  return (
    <>
      <PageHead eyebrow="Account" title="Settings" />
      <Profile user={user} />
      <Password />
      <Panel title="This server" flat>
        <dl className="dl">
          <dt>Mode</dt>
          <dd>{meta?.simulated ? `Demo — simulated YouTube, media in ${storagePlace(meta)}` : "Live — YouTube Data API, Cloudflare R2"}</dd>
          <dt>Publishing worker</dt>
          <dd>
            {meta?.worker?.schedule === "periodic"
              ? `Runs about every ${meta.worker.period_minutes} minutes (scheduled), so uploads start a few minutes after the chosen time`
              : "Always on"}
          </dd>
          <dt>Real uploads</dt>
          <dd>{meta?.real_uploads_enabled ? "Enabled by the operator" : "Disabled"}</dd>
          <dt>Version</dt>
          <dd className="mono">{meta?.version}</dd>
        </dl>
      </Panel>
      <DeleteAccount />
    </>
  );
}
