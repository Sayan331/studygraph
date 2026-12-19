/**
 * auth.ts - pure sign-in logic (no Supabase, no browser objects, so it is easy to test): where we may send the learner after sign-in, remembering
 * that page across the GitHub / email round trip, and turning a Supabase user into a name and an avatar for the header.
 * Why the care about `safeNext`: the sign-in page takes a `?next=` address. If we blindly redirected to it, a crafted link such as
 * /sign-in?next=//evil.com would send a freshly signed-in learner to another site (an "open redirect"). So only a plain in-app path is accepted.
 */
export const DEFAULT_NEXT = "/roadmaps";
const NEXT_KEY = "studygraph.next";
const NEXT_MAX_AGE_MS = 10 * 60_000;
const MAX_LENGTH = 2000;
const GITHUB_AVATARS = "https://avatars.githubusercontent.com/";

/** The page to open after sign-in: `raw` if it is a safe in-app path, otherwise My roadmaps. */
export function safeNext(raw: string | null | undefined): string {
  if (typeof raw !== "string" || raw.length === 0 || raw.length > MAX_LENGTH) return DEFAULT_NEXT;
  if (!raw.startsWith("/") || raw.startsWith("//")) return DEFAULT_NEXT;           // not a path, or a "protocol-relative" address (//other.site)
  if (/[\\\u0000-\u0020\u007f]/.test(raw)) return DEFAULT_NEXT;                    // backslashes, spaces, tabs, newlines: browsers treat some of these as "/"
  const path = raw.split(/[?#]/)[0] ?? raw;
  if (/(^|\/)\.\.?(\/|$)/.test(path) || /%(2f|5c)/i.test(path)) return DEFAULT_NEXT;     // no "../" tricks, no encoded slashes or backslashes: no real page of ours needs them
  if (path === "/sign-in" || path.startsWith("/auth/")) return DEFAULT_NEXT;       // never bounce back into the sign-in flow
  try {
    if (new URL(raw, "http://studygraph.invalid").origin !== "http://studygraph.invalid") return DEFAULT_NEXT;      // belt and braces: it must stay on our own origin
  } catch {
    return DEFAULT_NEXT;
  }
  return raw;
}

/** The address of the sign-in page that comes back to `next` afterwards. */
export const signInPath = (next: string): string => `/sign-in?next=${encodeURIComponent(safeNext(next))}`;

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

/** Remember where to go after sign-in (GitHub and the email link leave our site and come back to a different page, so the address alone cannot carry it). */
export function rememberNext(store: Store, next: string, now: number): void {
  try {
    store.setItem(NEXT_KEY, JSON.stringify({ path: safeNext(next), at: now }));
  } catch {
    /* storage blocked: we just go to My roadmaps afterwards */
  }
}

/** The remembered page, once: it is forgotten as it is read, and also when it is older than 10 minutes. Always re-checked with `safeNext`. */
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

/** A friendly name for the header: GitHub's full name or login, else the start of the email. */
export function displayName(user: UserLike): string {
  const meta = user?.user_metadata ?? {};
  for (const key of ["full_name", "name", "user_name"]) {
    const value = meta[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  const local = user?.email?.split("@")[0]?.trim();
  return local || "Signed in";
}

/** One or two capital letters for the avatar circle ("Ada Lovelace" -> "AL"). */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  const first = words[0]?.[0] ?? "";
  const last = words.length > 1 ? (words[words.length - 1]?.[0] ?? "") : "";
  return (first + last).toUpperCase() || "?";
}

/** The user's GitHub picture, or null. Only GitHub's own picture host is accepted (it is the one host the page's Content-Security-Policy allows). */
export function avatarUrl(meta: Record<string, unknown> | null | undefined): string | null {
  const value = meta?.avatar_url;
  return typeof value === "string" && value.startsWith(GITHUB_AVATARS) ? value : null;
}
