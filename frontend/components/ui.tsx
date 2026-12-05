"use client";

import { AlertTriangle, CheckCircle2, Info, Loader2, XCircle } from "lucide-react";
import { useEffect, useId, useRef, type ReactNode } from "react";

export function PageHead({ eyebrow, title, children, actions }: { eyebrow: string; title: string; children?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="page-head">
      <div style={{ minWidth: 0 }}>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        {children && <p>{children}</p>}
      </div>
      {actions && <div className="btn-row">{actions}</div>}
    </header>
  );
}

export function Panel({ title, description, actions, children, flat, id }: { title?: ReactNode; description?: ReactNode; actions?: ReactNode; children: ReactNode; flat?: boolean; id?: string }) {
  const hid = useId();
  return (
    <section className={`panel${flat ? " flat" : ""}`} id={id} aria-labelledby={title ? hid : undefined}>
      {(title || actions) && (
        <div className="panel-head">
          <div style={{ minWidth: 0 }}>
            {title && (
              <h2 className="section" id={hid}>
                {title}
              </h2>
            )}
            {description && <p>{description}</p>}
          </div>
          {actions && <div className="btn-row">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

export function Notice({ tone = "info", title, children }: { tone?: "info" | "warn" | "error" | "ok"; title?: string; children?: ReactNode }) {
  const Icon = tone === "error" ? XCircle : tone === "warn" ? AlertTriangle : tone === "ok" ? CheckCircle2 : Info;
  const color = tone === "error" ? "var(--critical)" : tone === "warn" ? "var(--amber)" : tone === "ok" ? "var(--ok)" : "var(--peri)";
  return (
    <div className={`notice ${tone}`} role={tone === "error" ? "alert" : "status"}>
      <Icon size={17} color={color} aria-hidden="true" />
      <div style={{ minWidth: 0 }}>
        {title && <strong style={{ display: "block" }}>{title}</strong>}
        {children}
      </div>
    </div>
  );
}

export function Busy({ text }: { text: string }) {
  return (
    <div className="notice" role="status" aria-live="polite">
      <Loader2 size={17} className="spin" color="var(--teal)" aria-hidden="true" />
      <span>{text}</span>
    </div>
  );
}

export function Skeleton({ height = 120 }: { height?: number }) {
  return <div className="skeleton" style={{ height }} aria-hidden="true" />;
}

export function LoadingPage({ label }: { label: string }) {
  return (
    <div className="grid" aria-busy="true">
      <span className="sr-only" role="status">
        {label}
      </span>
      <Skeleton height={64} />
      <Skeleton height={92} />
      <div className="grid cols-2">
        <Skeleton height={220} />
        <Skeleton height={220} />
      </div>
    </div>
  );
}

/** Empty state. Use `page` when it replaces a whole page (e.g. "not found"), so the page still has its one h1. */
export function Empty({ title, children, action, icon, page }: { title: string; children?: ReactNode; action?: ReactNode; icon?: ReactNode; page?: boolean }) {
  const H = page ? "h1" : "h2";
  return (
    <div className="empty">
      {icon}
      <H>{title}</H>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function Kpi({ label, value, sub, na }: { label: string; value: string; sub?: string; na?: boolean }) {
  return (
    <div className="kpi">
      <div className="kpi-label">{label}</div>
      <div className={`kpi-value${na ? " na" : ""}`}>{value}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: string; count?: number }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)}>
          {o.label}
          {o.count !== undefined && <span className="count">{o.count}</span>}
        </button>
      ))}
    </div>
  );
}

/** Native <dialog>: the browser traps focus and Escape closes it. */
export function Dialog({ open, title, children, onClose, footer, wide }: { open: boolean; title: string; children: ReactNode; onClose: () => void; footer?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const hid = useId();
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} className="modal" onClose={onClose} aria-labelledby={hid} style={wide ? { width: "min(640px, calc(100vw - 32px))" } : undefined}>
      <h2 id={hid} className="section" style={{ marginBottom: 10 }}>
        {title}
      </h2>
      <div className="stack" style={{ fontSize: 14 }}>
        {children}
      </div>
      {footer && (
        <div className="btn-row" style={{ marginTop: 18, justifyContent: "flex-end" }}>
          {footer}
        </div>
      )}
    </dialog>
  );
}

export function ConfirmDialog({ open, title, children, confirmLabel, onConfirm, onClose, busy, danger = true, confirmDisabled }: { open: boolean; title: string; children: ReactNode; confirmLabel: string; onConfirm: () => void; onClose: () => void; busy?: boolean; danger?: boolean; confirmDisabled?: boolean }) {
  return (
    <Dialog
      open={open}
      title={title}
      onClose={onClose}
      footer={
        <>
          <button className="btn ghost" type="button" onClick={onClose} disabled={busy}>
            Keep it
          </button>
          <button className={`btn ${danger ? "danger" : "primary"}`} type="button" onClick={onConfirm} disabled={busy || confirmDisabled}>
            {busy && <Loader2 size={15} className="spin" aria-hidden="true" />}
            {confirmLabel}
          </button>
        </>
      }
    >
      <div className="muted">{children}</div>
    </Dialog>
  );
}

export function Field({ label, hint, error, children, htmlFor, counter }: { label: string; hint?: ReactNode; error?: string; children: ReactNode; htmlFor: string; counter?: ReactNode }) {
  return (
    <div className="field">
      <div className="row between" style={{ gap: 6 }}>
        <label htmlFor={htmlFor}>{label}</label>
        {counter}
      </div>
      {children}
      {hint && !error && (
        <span className="hint" id={`${htmlFor}-hint`}>
          {hint}
        </span>
      )}
      {error && (
        <span className="field-error" id={`${htmlFor}-error`} role="alert">
          {error}
        </span>
      )}
    </div>
  );
}

export function describedBy(id: string, error?: string, hint?: unknown): string | undefined {
  if (error) return `${id}-error`;
  if (hint) return `${id}-hint`;
  return undefined;
}

export function Progress({ value, label, indeterminate }: { value?: number; label: string; indeterminate?: boolean }) {
  const pct = Math.max(0, Math.min(100, Math.round((value || 0) * 100)));
  return (
    <div
      className={`progress${indeterminate ? " indeterminate" : ""}`}
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={indeterminate ? undefined : pct}
    >
      <span style={indeterminate ? undefined : { width: `${pct}%` }} />
    </div>
  );
}

export function Stat({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div style={{ minWidth: 0 }}>
      <div className="faint">{label}</div>
      <div className="num" style={{ fontWeight: 750, overflowWrap: "anywhere" }}>
        {value}
      </div>
    </div>
  );
}
