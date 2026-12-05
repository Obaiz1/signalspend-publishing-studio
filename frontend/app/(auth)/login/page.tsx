"use client";

import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { Notice, Field, describedBy } from "@/components/ui";
import { api, ApiError, setCsrf } from "@/lib/api";
import { useSession } from "@/lib/session";
import type { User } from "@/lib/types";

function safeNext(next: string | null): string {
  // Only same-site relative paths: never an open redirect.
  return next && next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\") ? next : "/dashboard";
}

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const { user, setUser, refresh } = useSession();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [fields, setFields] = useState<Record<string, string>>({});
  const next = safeNext(params.get("next"));

  useEffect(() => {
    if (user) router.replace(next);
  }, [user, next, router]);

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
          const r = await api<{ user: User; csrf_token: string }>("/auth/login", { method: "POST", body: { email, password } });
          setCsrf(r.csrf_token);
          setUser(r.user);
          await refresh();
          router.replace(next);
        } catch (err) {
          if (err instanceof ApiError) {
            setFields(err.fieldErrors);
            setError(err.message);
          } else setError("Sign-in failed.");
        } finally {
          setBusy(false);
        }
      }}
    >
      <div>
        <h1>Sign in</h1>
        <p className="muted" style={{ margin: "6px 0 0" }}>
          Welcome back to the Publishing Studio.
        </p>
      </div>
      {params.get("deleted") && <Notice tone="ok">Your account was deleted. Remaining files are being purged.</Notice>}
      {error && <Notice tone="error">{error}</Notice>}
      <Field label="Email" htmlFor="email" error={fields.email}>
        <input id="email" className="input" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} aria-invalid={!!fields.email} aria-describedby={describedBy("email", fields.email)} />
      </Field>
      <Field label="Password" htmlFor="password" error={fields.password}>
        <input id="password" className="input" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} aria-invalid={!!fields.password} aria-describedby={describedBy("password", fields.password)} />
      </Field>
      <button className="btn primary" type="submit" disabled={busy || !email || !password}>
        {busy && <Loader2 size={16} className="spin" aria-hidden="true" />} Sign in
      </button>
      <p className="faint" style={{ margin: 0 }}>
        New here? <Link href="/register">Create an account</Link>
      </p>
    </form>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<div className="panel skeleton" style={{ height: 360 }} />}>
      <LoginForm />
    </Suspense>
  );
}
