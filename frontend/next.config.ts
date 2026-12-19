/**
 * next.config.ts - Next.js settings for StudyGraph's frontend.
 * Why: a strict Content-Security-Policy because the learner's LLM key lives in this origin's localStorage; no third-party scripts are
 * allowed to run on the page, and the browser may only talk to ourselves and the API address.
 */
import type { NextConfig } from "next";

const api = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";
const dev = process.env.NODE_ENV !== "production";

const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}`, // Next.js inlines small bootstrap scripts; no external scripts at all
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: https://i.ytimg.com",
  `connect-src 'self' ${api}${dev ? " ws://localhost:3000" : ""}`,
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join("; ");

const config: NextConfig = {
  reactStrictMode: true,
  devIndicators: false,
  async headers() {
    return [{ source: "/(.*)", headers: [{ key: "Content-Security-Policy", value: csp }, { key: "Referrer-Policy", value: "no-referrer" }] }];
  },
};

export default config;
