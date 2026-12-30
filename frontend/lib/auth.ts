/** Reject unsafe redirects to prevent open redirects. */
export const DEFAULT_NEXT = "/roadmaps";
const NEXT_KEY = "studygraph.next";
const NEXT_MAX_AGE_MS = 10 * 60_000;
const MAX_LENGTH = 2000;
const GITHUB_AVATARS = "https://avatars.githubusercontent.com/";

export function safeNext(raw: string | null | undefined): string {
  if (typeof raw !== "string" || raw.length === 0 || raw.length > MAX_LENGTH) return DEFAULT_NEXT;
  if (!raw.startsWith("/") || raw.startsWith("//")) return DEFAULT_NEXT;
  if (/[\\\u0000-\u0020\u007f]/.test(raw)) return DEFAULT_NEXT;
  const path = raw.split(/[?#]/)[0] ?? raw;
  if (/(^|\/)\.\.?(\/|$)/.test(path) || /%(2f|5c)/i.test(path)) return DEFAULT_NEXT;
  if (path === "/sign-in" || path.startsWith("/auth/")) return DEFAULT_NEXT;
  try {
    if (new URL(raw, "http://studygraph.invalid").origin !== "http://studygraph.invalid") return DEFAULT_NEXT;
  } catch {
    return DEFAULT_NEXT;
  }
  return raw;
}

export const signInPath = (next: string): string => `/sign-in?next=${encodeURIComponent(safeNext(next))}`;

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export function rememberNext(store: Store, next: string, now: number): void {
  try {
    store.setItem(NEXT_KEY, JSON.stringify({ path: safeNext(next), at: now }));
  } catch {
    /* Storage can be blocked; the safe default still applies. */
  }
}

export function takeNext(store: Store, now: number): string {
  try {
    const raw = store.getItem(NEXT_KEY);
    store.removeItem(NEXT_KEY);
    if (!raw) return DEFAULT_NEXT;
    const saved = JSON.parse(raw) as { path?: unknown; at?: unknown };
    if (typeof saved.at !== "number" || now - saved.at > NEXT_MAX_AGE_MS || now < saved.at) return DEFAULT_NEXT;
    return safeNext(typeof saved.path === "string" ? saved.path : null);
  } catch {
    return DEFAULT_NEXT;
  }
}

type UserLike = { email?: string | null; user_metadata?: Record<string, unknown> | null } | null | undefined;

export function displayName(user: UserLike): string {
  const meta = user?.user_metadata ?? {};
  for (const key of ["full_name", "name", "user_name"]) {
    const value = meta[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  const local = user?.email?.split("@")[0]?.trim();
  return local || "Signed in";
}

export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  const first = words[0]?.[0] ?? "";
  const last = words.length > 1 ? (words[words.length - 1]?.[0] ?? "") : "";
  return (first + last).toUpperCase() || "?";
}

/** Only the GitHub picture host is allowed by the page CSP. */
export function avatarUrl(meta: Record<string, unknown> | null | undefined): string | null {
  const value = meta?.avatar_url;
  return typeof value === "string" && value.startsWith(GITHUB_AVATARS) ? value : null;
}
