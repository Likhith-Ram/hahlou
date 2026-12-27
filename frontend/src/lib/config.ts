/**
 * lib/config.ts — Centralised environment configuration for Hahlou frontend.
 *
 * All API URLs are derived from a single NEXT_PUBLIC_API_BASE environment
 * variable. No component should hard-code "localhost:8000" or any other host.
 *
 * HTTP → WS  derivation is done here so there is exactly one place to update
 * when the backend host changes.
 */

/**
 * The base HTTP URL of the FastAPI backend.
 *
 * Set NEXT_PUBLIC_API_BASE in your .env.local (or deployment env) to the
 * full origin of the backend, e.g.:
 *
 *   NEXT_PUBLIC_API_BASE=https://api.hahlou.example.com
 *
 * Defaults to http://localhost:8000 for local development only.
 */
const rawBase = process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000";
// Normalize localhost to 127.0.0.1 to avoid Windows IPv6 (::1) ECONNREFUSED mismatch
export const API_BASE: string = rawBase.replace("://localhost:", "://127.0.0.1:");

/**
 * Same-origin proxy base via Next.js rewrites — completely avoids CORS and IPv6 issues
 */
export const PROXY_API_BASE: string = "/backend-api";

/**
 * Derive the WebSocket base URL from the HTTP base URL.
 *
 * http://...  →  ws://...
 * https://... →  wss://...
 */
export const WS_BASE: string = API_BASE.replace(/^http/, "ws");

/**
 * The API key sent with every authenticated request.
 * Only falls back to the local dev key outside production builds.
 */
export const API_KEY: string =
  process.env.NEXT_PUBLIC_API_KEY ||
  (process.env.NODE_ENV !== "production" ? "dev-key-change-me" : "");