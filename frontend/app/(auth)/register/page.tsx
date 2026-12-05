"use client";

import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Field, Notice, describedBy } from "@/components/ui";
import { api, ApiError, setCsrf } from "@/lib/api";
import { timezones } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { User } from "@/lib/types";

export default function RegisterPage() {
  const router = useRouter();
  const { user, setUser, refresh, meta } = useSession();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [tz, setTz] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [fields, setFields] = useState<Record<string, string>>({});
  const zones = useMemo(() => timezones(), []);

  useEffect(() => {
    if (user) router.replace("/dashboard");
  }, [user, router]);
  useEffect(() => {
    // Default to the browser's zone when the server recognises it.
    const guess = Intl.DateTimeFormat().resolvedOptions().timeZone;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setTz((t) => t || (zones.includes(guess) ? guess : meta?.default_timezone || "Asia/Karachi"));
  }, [meta, zones]);

  return (
    <form
      className="panel stack"
      noValidate
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError("");
        setFields({});
        try {
          const r = await api<{ user: User; csrf_token: string }>("/auth/register", {
            method: "POST",
            body: { display_name: name, email, password, timezone: tz },
          });
          setCsrf(r.csrf_token);
          setUser(r.user);
          await refresh();
          router.replace("/dashboard?welcome=1");
        } catch (err) {
          if (err instanceof ApiError) {
            setFields(err.fieldErrors);
            setError(err.message);
          } else setError("Registration failed.");
        } finally {
          setBusy(false);
        }
      }}
    >
      <div>
        <h1>Create your account</h1>
        <p className="muted" style={{ margin: "6px 0 0" }}>
          Each account sees only its own products, media, channels and schedules.
        </p>
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      <Field label="Display name" htmlFor="name" error={fields.display_name}>
        <input id="name" className="input" autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} aria-invalid={!!fields.display_name} aria-describedby={describedBy("name", fields.display_name)} />
      </Field>
      <Field label="Email" htmlFor="email" error={fields.email}>
        <input id="email" className="input" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} aria-invalid={!!fields.email} aria-describedby={describedBy("email", fields.email)} />
      </Field>
      <Field label="Password" htmlFor="password" hint="At least 10 characters. Avoid common or repetitive passwords." error={fields.password}>
        <input id="password" className="input" type="password" autoComplete="new-password" minLength={10} value={password} onChange={(e) => setPassword(e.target.value)} aria-invalid={!!fields.password} aria-describedby={describedBy("password", fields.password, true)} />
      </Field>
      <Field label="Time zone" htmlFor="tz" hint="Schedules are entered and shown in this zone. You can change it later." error={fields.timezone}>
        <select id="tz" className="select input" value={tz} onChange={(e) => setTz(e.target.value)} aria-describedby={describedBy("tz", fields.timezone, true)}>
          {zones.map((z) => (
            <option key={z} value={z}>
              {z}
            </option>
          ))}
        </select>
      </Field>
      <button className="btn primary" type="submit" disabled={busy || !name || !email || password.length < 10}>
        {busy && <Loader2 size={16} className="spin" aria-hidden="true" />} Create account
      </button>
      <p className="faint" style={{ margin: 0 }}>
        Already registered? <Link href="/login">Sign in</Link>
      </p>
    </form>
  );
}
