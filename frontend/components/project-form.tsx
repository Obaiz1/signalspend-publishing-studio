"use client";

import { Loader2 } from "lucide-react";
import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { Project } from "@/lib/types";
import { Field, Notice, describedBy } from "./ui";

const lines = (s: string) => s.split("\n").map((x) => x.trim()).filter(Boolean);
const commas = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

export function ProjectForm({ initial, onSaved, submitLabel }: { initial?: Project; onSaved: (p: Project) => void; submitLabel: string }) {
  const [f, setF] = useState({
    name: initial?.name || "",
    brand: initial?.brand || "",
    category: initial?.category || "",
    price_text: initial?.price_text || "",
    description: initial?.description || "",
    features: (initial?.features || []).join("\n"),
    target_audience: initial?.target_audience || "",
    keywords: (initial?.keywords || []).join(", "),
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [fields, setFields] = useState<Record<string, string>>({});
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value });

  return (
    <form
      className="stack"
      noValidate
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError("");
        setFields({});
        const body = { ...f, features: lines(f.features), keywords: commas(f.keywords) };
        try {
          const p = initial
            ? await api<Project>(`/projects/${initial.id}`, { method: "PATCH", body: { ...body, version: initial.version } })
            : await api<Project>("/projects", { method: "POST", body });
          onSaved(p);
        } catch (err) {
          if (err instanceof ApiError) {
            setFields(err.fieldErrors);
            setError(err.code === "version_conflict" ? "This project changed in another tab. Reload the page to see the latest version." : err.message);
          } else setError("Saving failed.");
        } finally {
          setBusy(false);
        }
      }}
    >
      {error && <Notice tone="error">{error}</Notice>}
      <div className="form-grid">
        <Field label="Product name" htmlFor="pf-name" error={fields.name}>
          <input id="pf-name" className="input" required maxLength={120} value={f.name} onChange={set("name")} aria-invalid={!!fields.name} aria-describedby={describedBy("pf-name", fields.name)} />
        </Field>
        <Field label="Brand" htmlFor="pf-brand" error={fields.brand}>
          <input id="pf-brand" className="input" maxLength={120} value={f.brand} onChange={set("brand")} />
        </Field>
        <Field label="Category" htmlFor="pf-cat" error={fields.category}>
          <input id="pf-cat" className="input" maxLength={80} value={f.category} onChange={set("category")} placeholder="e.g. Home, Beauty, Outdoor" />
        </Field>
        <Field label="Price (as shown to buyers)" htmlFor="pf-price" error={fields.price_text}>
          <input id="pf-price" className="input" maxLength={60} value={f.price_text} onChange={set("price_text")} placeholder="e.g. PKR 7,999" />
        </Field>
      </div>
      <Field label="Description" htmlFor="pf-desc" error={fields.description} counter={<span className={`counter${f.description.length > 5000 ? " over" : ""}`}>{f.description.length}/5000</span>}>
        <textarea id="pf-desc" className="input" rows={4} value={f.description} onChange={set("description")} />
      </Field>
      <div className="grid cols-2">
        <Field label="Key features" htmlFor="pf-feat" hint="One per line (up to 20)." error={fields.features}>
          <textarea id="pf-feat" className="input" rows={4} value={f.features} onChange={set("features")} aria-describedby={describedBy("pf-feat", fields.features, true)} />
        </Field>
        <div className="stack">
          <Field label="Target audience" htmlFor="pf-aud" error={fields.target_audience}>
            <input id="pf-aud" className="input" maxLength={300} value={f.target_audience} onChange={set("target_audience")} />
          </Field>
          <Field label="Keywords" htmlFor="pf-kw" hint="Comma separated (up to 30)." error={fields.keywords}>
            <input id="pf-kw" className="input" value={f.keywords} onChange={set("keywords")} aria-describedby={describedBy("pf-kw", fields.keywords, true)} />
          </Field>
        </div>
      </div>
      <div className="btn-row">
        <button className="btn primary" type="submit" disabled={busy || !f.name.trim()}>
          {busy && <Loader2 size={16} className="spin" aria-hidden="true" />} {submitLabel}
        </button>
      </div>
    </form>
  );
}
