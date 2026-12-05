import Link from "next/link";

export default function NotFound() {
  return (
    <main className="auth-wrap" id="main" tabIndex={-1}>
      <div className="auth-card panel">
        <div className="eyebrow">404</div>
        <h1>Page not found</h1>
        <p className="muted" style={{ margin: 0 }}>
          That address doesn&apos;t exist in the Publishing Studio.
        </p>
        <div className="btn-row">
          <Link className="btn primary" href="/dashboard">
            Go to the dashboard
          </Link>
          <Link className="btn ghost" href="/">
            Home
          </Link>
        </div>
      </div>
    </main>
  );
}
