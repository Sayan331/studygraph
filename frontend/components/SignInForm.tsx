"use client";
/**
 * SignInForm.tsx - the sign-in screen: "Continue with GitHub" and an email link (no password anywhere).
 * Why: StudyGraph keeps each learner's roadmaps and progress private, so a visitor must sign in first (the sample roadmap is the one public page).
 * Both methods leave this site and come back to /auth/callback; the page to open afterwards is remembered first (lib/auth.ts), after a safety check.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { safeNext } from "@/lib/auth";
import { sendMagicLink, signInWithGitHub, useAuth } from "@/lib/authStore";
import { signInMethods } from "@/lib/access";
import { SIGN_IN_METHODS } from "@/lib/config";
import { authConfigured } from "@/lib/supabase";
import { AccessLink } from "./AccessLink";
import { SAMPLE_ROADMAP_ID } from "./Header";

const methods = signInMethods(SIGN_IN_METHODS);
const input = "mt-1 w-full rounded-lg border border-line bg-panel2 px-3 py-2 text-base";
const wantedPage = () => safeNext(new URLSearchParams(window.location.search).get("next"));

export function SignInForm() {
  const router = useRouter();
  const status = useAuth((s) => s.status);
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState<"github" | "email" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sentTo, setSentTo] = useState<string | null>(null);

  useEffect(() => { if (status === "signedIn") router.replace(wantedPage()); }, [status, router]);     // already signed in: nothing to do here

  if (!authConfigured) {
    return (
      <p role="alert" className="rounded-2xl border-[0.8px] border-line bg-panel p-4 text-sm">
        Sign-in is not set up on this copy of the site yet. The site admin needs to add <code>NEXT_PUBLIC_SUPABASE_URL</code> and <code>NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY</code> to <code>frontend/.env.local</code> and restart.
      </p>
    );
  }

  async function github() {
    setBusy("github"); setError(null);
    const problem = await signInWithGitHub(wantedPage());
    if (problem) { setError(problem); setBusy(null); }
  }

  async function emailLink(event: React.FormEvent) {
    event.preventDefault();
    if (!/^\S+@\S+\.\S+$/.test(email.trim())) { setError("Please type your email address."); return; }
    setBusy("email"); setError(null);
    const problem = await sendMagicLink(email, wantedPage());
    setBusy(null);
    if (problem) setError(problem); else setSentTo(email.trim());
  }

  if (sentTo) {
    return (
      <div role="status" className="card p-6">
        <h2 className="text-xl font-medium tracking-[-0.03em]">Check your email</h2>
        <p className="mt-2 text-muted">We sent a sign-in link to <b className="text-white">{sentTo}</b>. Open it <b className="text-white">in this browser</b> and you are in. The link works once and expires soon.</p>
        <button type="button" onClick={() => setSentTo(null)} className="mt-4 text-sm underline">Use a different email</button>
      </div>
    );
  }

  return (
    <div className="card p-6">
      <button type="button" onClick={github} disabled={busy !== null} className="btn-primary w-full">{busy === "github" ? "Opening GitHub…" : "Continue with GitHub"}</button>
      {methods.includes("email") && (<>
      <p className="my-5 text-center text-xs uppercase tracking-widest text-muted" aria-hidden>or</p>
      <form onSubmit={emailLink} noValidate>
        <label htmlFor="email" className="block text-sm font-medium">Email me a sign-in link</label>
        <input id="email" type="email" autoComplete="email" className={input} value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" aria-invalid={error !== null && busy === null} />
        <button type="submit" disabled={busy !== null} className="btn-secondary mt-3 w-full">{busy === "email" ? "Sending…" : "Send me a link"}</button>
      </form>
      </>)}
      {error && <p role="alert" className="mt-4 text-sm text-bad">{error}</p>}
      <p className="mt-6 text-xs text-muted">No password to remember. We only use your email address to recognise you. Just looking? <Link className="underline" href={`/r/${SAMPLE_ROADMAP_ID}`}>Open the sample roadmap</Link> without signing in.</p>
      <p className="mt-2 text-xs text-muted">Signing in lets you tick off what you have learnt. Building your own roadmap is invite-only: <AccessLink />.</p>
    </div>
  );
}
