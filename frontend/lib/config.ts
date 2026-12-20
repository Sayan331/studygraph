/**
 * config.ts - the one place that knows where the backend lives.
 * Why: every API call goes through lib/api.ts, which reads this; the address comes from NEXT_PUBLIC_API_URL (see .env.local.example).
 */
/** Which sign-in methods the sign-in page offers: "github", "email" or "github,email" (default). The live site starts with GitHub only (backend). */
export const SIGN_IN_METHODS = process.env.NEXT_PUBLIC_SIGN_IN_METHODS ?? "github,email";
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";
