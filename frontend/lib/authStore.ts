"use client";
/**
 * authStore.ts - who is signed in, and the sign-in / sign-out actions (GitHub, email link, sign-out).
 * Why: the header, the protected pages and the progress boxes all need to know "signed in or not" - one small store instead of passing it around.
 * Everything that talks to Supabase lives here; the pure decisions (safe redirect, names) are in lib/auth.ts, the API's 401 handling is in lib/api.ts.
 * `status` is "loading" until supabase-js has read the saved session from this browser (a split second), so a page never flashes "signed out" for
 * someone who is signed in.
 */
import type { Session } from "@supabase/supabase-js";
import { create } from "zustand";
import { onUnauthorized } from "./api";
import { avatarUrl, displayName, rememberNext, signInPath, takeNext } from "./auth";
import { getSupabase } from "./supabase";

export type AuthUser = { id: string; email: string | null; name: string; avatar: string | null };
type AuthState = { status: "loading" | "signedOut" | "signedIn"; user: AuthUser | null };

export const useAuth = create<AuthState>(() => ({ status: "loading", user: null }));

function apply(session: Session | null): void {
  if (!session) {
    useAuth.setState({ status: "signedOut", user: null });
    return;
  }
  const u = session.user;
  useAuth.setState({
    status: "signedIn",
    user: { id: u.id, email: u.email ?? null, name: displayName(u), avatar: avatarUrl(u.user_metadata) },
  });
}

let started = false;
let leaving = false;

/** Start listening once for the whole app (called from Providers). */
export function startAuth(): void {
  if (started) return;
  started = true;
  const supabase = getSupabase();
  if (!supabase) {
    useAuth.setState({ status: "signedOut", user: null });
    return;
  }
  supabase.auth.onAuthStateChange((_event, session) => apply(session));            // fires first with the saved session, then on every sign-in / sign-out / renewal
  void supabase.auth.getSession().then(({ data }) => apply(data.session));

  // The API said 401: our login is missing or no longer valid. Forget it on this device and go to sign-in, coming back here afterwards.
  onUnauthorized(() => {
    const here = window.location.pathname;
    if (leaving || here === "/sign-in" || here.startsWith("/auth/")) return;
    leaving = true;
    void supabase.auth.signOut({ scope: "local" }).finally(() => window.location.assign(signInPath(here + window.location.search)));
  });
}

const message = (text: string | undefined): string => {
  const t = (text ?? "").toLowerCase();
  if (t.includes("rate limit") || t.includes("too many") || t.includes("seconds")) return "Too many sign-in emails were requested. Please wait a little and try again.";
  if (t.includes("invalid") && t.includes("email")) return "That email address does not look right.";
  return "Sign-in did not work. Please try again.";
};

export async function signInWithGitHub(next: string): Promise<string | null> {
  const supabase = getSupabase();
  if (!supabase) return "Sign-in is not set up on this site yet.";
  rememberNext(window.localStorage, next, Date.now());
  const { error } = await supabase.auth.signInWithOAuth({ provider: "github", options: { redirectTo: `${window.location.origin}/auth/callback` } });
  return error ? message(error.message) : null;                                    // on success the browser is already leaving for GitHub
}

export async function sendMagicLink(email: string, next: string): Promise<string | null> {
  const supabase = getSupabase();
  if (!supabase) return "Sign-in is not set up on this site yet.";
  rememberNext(window.localStorage, next, Date.now());
  const { error } = await supabase.auth.signInWithOtp({ email: email.trim(), options: { emailRedirectTo: `${window.location.origin}/auth/callback`, shouldCreateUser: true } });
  return error ? message(error.message) : null;
}

const exchanges = new Map<string, Promise<string | null>>();

/** Swap the one-time `code` from the sign-in link for a session. Safe to call twice with the same code (React's dev double-run): the second call shares the first's answer. */
export function completeSignIn(code: string): Promise<string | null> {
  let pending = exchanges.get(code);
  if (!pending) {
    const supabase = getSupabase();
    pending = supabase
      ? supabase.auth.exchangeCodeForSession(code).then(({ error }) => (error ? failure(error.message) : null))
      : Promise.resolve("Sign-in is not set up on this site yet.");
    exchanges.set(code, pending);
  }
  return pending;
}

const failure = (text: string): string =>
  text.toLowerCase().includes("verifier")
    ? "This sign-in link has to be opened in the same browser where you asked for it. Please request a new link here and open it in this browser."
    : "That sign-in link did not work (it may have expired or been used already). Please try again.";

/** The page to open after sign-in (remembered before we left for GitHub or the email). */
export const nextAfterSignIn = (): string => takeNext(window.localStorage, Date.now());

/** Sign out of this device. The caller decides about the saved LLM key (see UserMenu). */
export async function signOut(): Promise<void> {
  await getSupabase()?.auth.signOut();
  apply(null);
}

