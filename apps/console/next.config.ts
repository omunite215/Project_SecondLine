import type { NextConfig } from "next";

// OM-21: no telemetry, no remote images, strict headers. The console is never a security boundary (the ledger decides),
// but it holds a reviewer token server-side, so it does not frame, sniff or leak referrers.
const config: NextConfig = {
  poweredByHeader: false,
  reactStrictMode: true,
  // SH-16: Tailwind v4 through its Turbopack loader (Next 16 docs, getting-started/css.md).
  turbopack: { rules: { "*.css": { loaders: ["@tailwindcss/turbopack"] } } },
  async headers() {
    return [{
      source: "/:path*",
      headers: [
        { key: "X-Frame-Options", value: "DENY" },
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "Referrer-Policy", value: "no-referrer" },
        { key: "Content-Security-Policy", value: "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'" + (process.env.NODE_ENV === "development" ? " 'unsafe-eval'" : "") + "; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'" },
      ],
    }];
  },
};
export default config;
