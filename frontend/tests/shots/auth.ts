/**
 * auth.ts - Playwright helpers for the signed-in state. No real Supabase is ever contacted by the tests.
 * `signedIn(page)` plants a Supabase-shaped session in this browser's localStorage so the UI believes someone is signed in, and watches the calls to
 * our API: it RECORDS the Authorization header the app sent (to prove the bearer token is attached) and then REMOVES it before the request reaches
 * the real local backend, because a fake token is (rightly) rejected by the real token check. The local backend runs with the dev bypass for these
 * tests (APP_ENV=local, ALLOW_DEV_BYPASS=true), so a token-less request from this machine acts as the dev user. The real token check is proven by
 * the backend tests (tests/test_auth_jwt.py, test_route_access.py), `scripts.smoke_ownership_db`, and the owner's manual check with a real sign-in.
 * `mockSupabase(page)` answers the few Supabase auth calls the app makes (sign-in link, code exchange, sign-out) with canned replies.
 */
import type { Page, Route } from "@playwright/test";

export const SESSION_KEY = "studygraph.auth";
export const ADA = { id: "11111111-2222-4333-8444-555555555555", email: "ada@example.com", name: "Ada Lovelace", avatar: "https://avatars.githubusercontent.com/u/1?v=4" };
export const TOKEN = fakeJwt();
// A small purple-and-white picture standing in for the GitHub avatar, so no request leaves the machine.
const AVATAR = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><rect width="40" height="40" fill="#6B4CEB"/><circle cx="20" cy="15" r="7" fill="#fff"/><path d="M6 40c2-11 10-14 14-14s12 3 14 14z" fill="#fff"/></svg>`;

function b64(value: object): string { return Buffer.from(JSON.stringify(value)).toString("base64url"); }

/** A structurally valid but UNSIGNED token (the backend would reject it; the browser only needs it to look like one). */
function fakeJwt(): string {
  return `${b64({ alg: "ES256", typ: "JWT", kid: "test" })}.${b64({ sub: ADA.id, role: "authenticated", aud: "authenticated", exp: 4_102_444_800 })}.c2lnbmF0dXJl`;
}

export function sessionFor(user: { id: string; email: string; name: string; avatar?: string | null }) {
  return {
    access_token: TOKEN, refresh_token: "refresh-test", token_type: "bearer", expires_in: 3600, expires_at: Math.floor(Date.now() / 1000) + 3600,
    user: { id: user.id, aud: "authenticated", role: "authenticated", email: user.email, app_metadata: { provider: "github" }, user_metadata: { full_name: user.name, ...(user.avatar ? { avatar_url: user.avatar } : {}) }, created_at: "2026-12-20T00:00:00Z" },
  };
}

const isApi = (url: URL) => url.port === "8000";

export async function signedIn(page: Page, options: { withAvatar?: boolean } = {}): Promise<{ authHeaders: (string | undefined)[] }> {
  const seen: (string | undefined)[] = [];
  const session = JSON.stringify(sessionFor({ ...ADA, avatar: options.withAvatar === false ? null : ADA.avatar }));
  // Seeded once per browser tab (sessionStorage flag), so a test that signs out and reloads stays signed out.
  await page.addInitScript(([key, value]) => {
    if (!sessionStorage.getItem("__seeded")) { sessionStorage.setItem("__seeded", "1"); localStorage.setItem(key!, value!); }
  }, [SESSION_KEY, session]);
  await page.route("https://avatars.githubusercontent.com/**", (route) => route.fulfill({ status: 200, contentType: "image/svg+xml", body: AVATAR }));
  await page.route(isApi, async (route) => {
    const headers = { ...route.request().headers() };
    seen.push(headers.authorization);
    delete headers.authorization;
    await route.continue({ headers });
  });
  return { authHeaders: seen };
}

export type SupabaseCalls = { otp: { url: URL; body: Record<string, unknown> }[]; token: number; logout: number };

/** Canned answers for Supabase's auth endpoints (any host: matched by path, so it works whatever project address .env.local has). */
export async function mockSupabase(page: Page, options: { otpStatus?: number; tokenFails?: boolean } = {}): Promise<SupabaseCalls> {
  const calls: SupabaseCalls = { otp: [], token: 0, logout: 0 };
  await page.route(/\/auth\/v1\/otp/, async (route: Route) => {
    calls.otp.push({ url: new URL(route.request().url()), body: route.request().postDataJSON() });
    if (options.otpStatus && options.otpStatus !== 200) return route.fulfill({ status: options.otpStatus, json: { code: options.otpStatus, error_code: "over_email_send_rate_limit", msg: "email rate limit exceeded" } });
    return route.fulfill({ status: 200, json: {} });
  });
  await page.route(/\/auth\/v1\/authorize/, (route) => route.fulfill({ status: 302, headers: { location: "http://localhost:3000/auth/callback?code=github-code-1" } }));
  await page.route(/\/auth\/v1\/token/, (route) => {
    calls.token++;
    if (options.tokenFails) return route.fulfill({ status: 400, json: { code: 400, error_code: "flow_state_not_found", msg: "invalid flow state, no valid flow state found" } });
    return route.fulfill({ status: 200, json: sessionFor(ADA) });
  });
  await page.route(/\/auth\/v1\/logout/, (route) => { calls.logout++; return route.fulfill({ status: 204, body: "" }); });
  await page.route(/\/auth\/v1\/user/, (route) => route.fulfill({ status: 200, json: sessionFor(ADA).user }));
  return calls;
}
