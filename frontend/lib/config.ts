/**
 * config.ts - the one place that knows where the backend lives.
 * Why: every API call goes through lib/api.ts, which reads this; the address comes from NEXT_PUBLIC_API_URL (see .env.local.example).
 */
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";
