import type { NextConfig } from "next";

const apiUpstream = process.env.API_UPSTREAM ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  /* config options here */
  cacheComponents: true,
  partialPrefetching: true,
  // The signed-in area is a browser-rendered app behind a client-side session check.
  // Instant-navigation validation only runs on segments that ask for it.
  experimental: {
    instantInsights: { validationLevel: "manual-warning" },
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  // Same-origin path for the browser, so the session cookie works on any host name.
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${apiUpstream}/api/:path*` },
    ];
  },
};

export default nextConfig;
