"use client";

import {
  CalendarDays,
  CircleHelp,
  Clapperboard,
  FolderKanban,
  Images,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Menu,
  Moon,
  Send,
  Settings,
  Sun,
  Tv,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { useRequireUser, useSession } from "@/lib/session";
import { SimBadge } from "./status";
import { LoadingPage, Notice } from "./ui";

export const NAV = [
  { label: "Overview", items: [{ href: "/dashboard", label: "Dashboard", icon: LayoutDashboard }] },
  {
    label: "Create",
    items: [
      { href: "/projects", label: "Products & projects", icon: FolderKanban },
      { href: "/media", label: "Media library", icon: Images },
    ],
  },
  {
    label: "Publish",
    items: [
      { href: "/publish/new", label: "Schedule a video", icon: Send },
      { href: "/calendar", label: "Calendar", icon: CalendarDays },
      { href: "/queue", label: "Publishing queue", icon: ListChecks },
    ],
  },
  {
    label: "Account",
    items: [
      { href: "/channels", label: "YouTube channels", icon: Tv },
      { href: "/settings", label: "Settings", icon: Settings },
      { href: "/help", label: "Help & statuses", icon: CircleHelp },
    ],
  },
];
const ALL = NAV.flatMap((g) => g.items);

export function ThemeToggle() {
  const [theme, setTheme] = useState<"dark" | "light" | null>(null);
  useEffect(() => {
    // Read the theme the pre-paint script applied.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setTheme((document.documentElement.dataset.theme as "dark" | "light") || "dark");
  }, []);
  const next = theme === "light" ? "dark" : "light";
  return (
    <button
      type="button"
      className="btn ghost sm"
      aria-label={`Switch to ${next} theme`}
      onClick={() => {
        document.documentElement.dataset.theme = next;
        try {
          localStorage.setItem("signalspend.theme", next);
        } catch {
          /* preference not persisted */
        }
        setTheme(next);
      }}
    >
      {theme === "light" ? <Moon size={16} aria-hidden="true" /> : <Sun size={16} aria-hidden="true" />}
    </button>
  );
}

export function Brand({ sub = "Video Publishing Studio" }: { sub?: string }) {
  return (
    <Link href="/" className="brand">
      <span className="brand-mark" aria-hidden="true">
        <Clapperboard size={16} />
      </span>
      <span className="brand-name">
        SignalSpend AI
        <small>{sub}</small>
      </span>
    </Link>
  );
}

export function StudioShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const user = useRequireUser();
  const { meta, error, refresh, signOut, loading } = useSession();
  const [open, setOpen] = useState(false);
  const current = ALL.filter((i) => pathname === i.href || pathname.startsWith(`${i.href}/`)).sort((a, b) => b.href.length - a.href.length)[0];
  useEffect(() => {
    // Close the mobile navigation after route changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setOpen(false);
  }, [pathname]);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  if (error && !user) {
    return (
      <main className="public-main" id="main" tabIndex={-1}>
        <Notice tone="error" title="The Publishing Studio API is unavailable">
          {error}{" "}
          <button className="btn sm" type="button" onClick={() => void refresh()} style={{ marginTop: 8 }}>
            Retry
          </button>
        </Notice>
      </main>
    );
  }
  if (loading || !user) {
    return (
      <main className="public-main" id="main" tabIndex={-1}>
        <LoadingPage label="Checking your session" />
      </main>
    );
  }
  return (
    <div className="shell">
      <nav className="rail" data-open={open} aria-label="Primary">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <Brand />
          <button className="btn ghost sm menu-toggle" type="button" aria-label="Close navigation" onClick={() => setOpen(false)} style={{ color: "#fff" }}>
            <X size={18} aria-hidden="true" />
          </button>
        </div>
        {NAV.map((group) => (
          <div className="nav-group" key={group.label}>
            <div className="nav-label">{group.label}</div>
            {group.items.map(({ href, label, icon: Icon }) => (
              <Link key={href} href={href} className="nav-link" aria-current={current?.href === href ? "page" : undefined}>
                <Icon size={17} aria-hidden="true" />
                {label}
              </Link>
            ))}
          </div>
        ))}
        <div className="rail-foot">
          <div style={{ fontWeight: 700, color: "#c3cfe1" }}>{meta?.simulated ? "Demo mode — simulated YouTube" : "Live mode"}</div>
          <div>
            {meta?.storage === "database-demo"
              ? "Hosted demo · private demo database"
              : meta?.simulated
                ? "Local private storage · nothing leaves this machine"
                : "Cloudflare R2 · YouTube Data API"}
          </div>
        </div>
      </nav>
      <div className="main">
        <header className="topbar">
          <button className="btn ghost sm menu-toggle" type="button" aria-label="Open navigation" aria-expanded={open} onClick={() => setOpen(true)}>
            <Menu size={18} aria-hidden="true" />
          </button>
          <div className="crumbs" aria-label="Breadcrumb">
            <span>Publishing Studio</span>
            <span aria-hidden="true">/</span>
            <strong aria-current="page">{current?.label || "Page"}</strong>
          </div>
          <div className="topbar-right">
            {meta?.simulated && <SimBadge label="Demo · simulated" />}
            <span className="faint topbar-user" title={user.email} style={{ maxWidth: 180, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {user.display_name}
            </span>
            <ThemeToggle />
            <button
              type="button"
              className="btn ghost sm"
              onClick={async () => {
                await signOut();
                router.replace("/login");
              }}
            >
              <LogOut size={15} aria-hidden="true" /> Sign out
            </button>
          </div>
        </header>
        <main className="content" id="main" tabIndex={-1}>
          {children}
        </main>
      </div>
    </div>
  );
}
