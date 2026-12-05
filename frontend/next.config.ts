import type { NextConfig } from "next";

// Server-side only (never NEXT_PUBLIC_*). Rewrites and headers are resolved at build time.
const API_INTERNAL = process.env.P4_API_INTERNAL_URL || "http://127.0.0.1:8004";
// Browser-visible origins that serve signed media: the API in demo mode, R2 in live mode.
const API_ORIGIN = process.env.P4_API_ORIGIN || "http://localhost:8004";
const STORAGE = (process.env.P4_STORAGE_ORIGINS || "")
  .split(",")
  .map((s) => s.trim())
  .filter(Boolean);
const dev = process.env.NODE_ENV === "development";

const mediaSrc = ["'self'", "blob:", "data:", API_ORIGIN, ...STORAGE].join(" ");
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  `img-src ${mediaSrc}`,
  `media-src ${mediaSrc}`,
  `connect-src 'self' ${[API_ORIGIN, ...STORAGE].join(" ")}${dev ? " ws: wss:" : ""}`,
  "font-src 'self' data:",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const config: NextConfig = {
  devIndicators: false,
  poweredByHeader: false,
  async rewrites() {
    // On Vercel the API is a Python function on the same domain, routed by vercel.json; no proxy needed.
    if (process.env.VERCEL) return [];
    return [{ source: "/api/publishing/v1/:path*", destination: `${API_INTERNAL}/api/publishing/v1/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: csp },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};
export default config;
