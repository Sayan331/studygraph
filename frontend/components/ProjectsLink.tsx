"use client";
/**
 * ProjectsLink.tsx - the "Projects" link of the top bar. It shows only when the server says Projects is switched on (until it answers: hidden).
 * On a phone it shows only to a signed-in learner: the page needs sign-in, and beside the
 * wider "Sign in" button the link would not fit. It is its own component because it reads who is signed in, and Header.tsx also exports
 * constants that pages rendered on the server import.
 */
import Link from "next/link";
import { useAuth } from "@/lib/authStore";
import { useHealth } from "@/lib/health";

export function ProjectsLink({ className }: { className: string }) {
  const signedIn = useAuth((s) => s.status === "signedIn");
  const on = useHealth().data?.projects === true;
  if (!on) return null;
  return <Link className={`${className} ${signedIn ? "" : "hidden sm:inline-block"}`} href="/projects">Projects</Link>;
}
