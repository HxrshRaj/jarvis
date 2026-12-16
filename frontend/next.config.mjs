import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.dirname(fileURLToPath(import.meta.url));
// Where the backend listens, as seen from the Next.js server. Rewrites are fixed at build time.
const backend = (process.env.BACKEND_URL || "http://localhost:8000").replace(/\/$/, "");
/** @type {import('next').NextConfig} */
export default {
  reactStrictMode: true,
  outputFileTracingRoot: root,
  experimental: { proxyTimeout: 310_000 },  // local models can take minutes on slow computers
  // The browser only ever talks to this origin, so the session cookie is first-party.
  rewrites: async () => [
    { source: "/api/:path*", destination: `${backend}/api/:path*` },
    { source: "/health/:path*", destination: `${backend}/health/:path*` },
  ],
  headers: async () => [{
    source: "/:path*",
    headers: [
      { key: "X-Frame-Options", value: "DENY" }, { key: "X-Content-Type-Options", value: "nosniff" },
      { key: "Referrer-Policy", value: "no-referrer" }, { key: "Permissions-Policy", value: "camera=(), geolocation=(), microphone=(self)" },
    ],
  }],
};
