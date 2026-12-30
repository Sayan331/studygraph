"use client";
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
