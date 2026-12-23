import type { NextConfig } from "next";

const backendOrigin = process.env.BACKEND_INTERNAL_URL?.replace(/\/$/, "");

const nextConfig: NextConfig = {
  output: "standalone",
  reactStrictMode: true,
  // Same-origin proxy for /api/* on Vercel Hobby so HttpOnly SameSite=Lax admin cookies
  // work across all browsers without third-party cookie restrictions.
  // Gateway SSE streaming (/v1/chat/completions) stays direct to Render via NEXT_PUBLIC_API_URL.
  async rewrites() {
    if (!backendOrigin) {
      return [];
    }
    return [
      {
        source: "/api/:path*",
        destination: `${backendOrigin}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
