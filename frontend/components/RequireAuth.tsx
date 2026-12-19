"use client";
/**
 * RequireAuth.tsx - wraps a page that only makes sense when signed in (New roadmap, My roadmaps). A signed-out visitor is sent to the sign-in page,
 * which brings them back here afterwards. This is a convenience for the visitor: the REAL protection is the API, which refuses these calls without a login.
 * Nothing of the wrapped page is rendered (and so no request is made) until we know the learner is signed in.
 */
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { signInPath } from "@/lib/auth";
import { useAuth } from "@/lib/authStore";

export function RequireAuth({ children }: { children: React.ReactNode }) {
  const status = useAuth((s) => s.status);
  const pathname = usePathname();
  const router = useRouter();
  useEffect(() => { if (status === "signedOut") router.replace(signInPath(pathname + window.location.search)); }, [status, pathname, router]);
  if (status !== "signedIn") return <p role="status" className="px-5 py-10 text-muted">{status === "loading" ? "Checking your sign-in…" : "Taking you to sign-in…"}</p>;
  return <>{children}</>;
}
