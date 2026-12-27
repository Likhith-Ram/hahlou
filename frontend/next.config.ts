import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  images: {
    // Enable modern WebP/AVIF output for all images
    formats: ["image/avif", "image/webp"],
    // Compress images aggressively
    minimumCacheTTL: 60 * 60 * 24 * 30, // 30 days
    // Restrict to trusted domains (add more as needed)
    remotePatterns: [],
  },
  // Compress gzip for all JS/CSS/HTML outputs
  compress: true,
  turbopack: { root: __dirname },
  async rewrites() {
    const backendBase = (
      process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000"
    )
      .replace("://localhost:", "://127.0.0.1:")
      .replace(/\/+$/, "");
    return [
      {
        source: "/backend-api/:path*",
        destination: `${backendBase}/:path*`,
      },
    ];
  },
};

export default nextConfig;
