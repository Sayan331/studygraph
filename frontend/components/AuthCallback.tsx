"use client";
/**
 * AuthCallback.tsx - the page GitHub and the email link send the learner back to. It swaps the one-time `code` in the address for a session, then
 * opens the page the learner wanted (checked by `safeNext` inside `takeNext`). If anything went wrong it says so and links back to sign-in.
 * Why a ref: React's dev mode runs effects twice; the guard makes sure we finish sign-in and navigate exactly once.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { completeSignIn, nextAfterSignIn } from "@/lib/authStore";

/** Supabase reports problems as ?error_description=... (or in the #fragment). Show them as plain text only. */
function problemInAddress(): string | null {
  const merged = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  new URLSearchParams(window.location.search).forEach((v, k) => merged.set(k, v));
  if (!merged.get("error") && !merged.get("error_description")) return null;
  return "Sign-in was cancelled or refused. Please try again.";
}

export function AuthCallback() {
  const router = useRouter();
  const started = useRef(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const refused = problemInAddress();
    const code = new URLSearchParams(window.location.search).get("code");
    // One promise for every outcome, so the page state is only ever set from a callback (not synchronously inside the effect).
    const outcome: Promise<string | null> = refused ? Promise.resolve(refused)
      : code ? completeSignIn(code)
      : Promise.resolve("There is nothing to finish here: this page is where sign-in links arrive.");
    void outcome.then((failure) => {
      if (failure) setProblem(failure);
      else router.replace(nextAfterSignIn());
    });
  }, [router]);

  if (!problem) return <p role="status" className="text-muted">Signing you in…</p>;
  return (
    <div role="alert" className="card p-6">
      <p>{problem}</p>
      <Link href="/sign-in" className="btn-primary btn-sm mt-4">Back to sign-in</Link>
    </div>
  );
}
