"use client";
// React development mode can run this effect twice, so process the callback once.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { completeSignIn, nextAfterSignIn } from "@/lib/authStore";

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
