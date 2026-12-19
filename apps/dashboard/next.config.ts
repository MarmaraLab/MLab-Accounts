import type { NextConfig } from "next";

// Built to plain files (out/) that the PC server serves: no Node.js at run time (ADR 0009).
// Cache Components and Partial Prefetching don't work with a static export, so they stay off.
const nextConfig: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
