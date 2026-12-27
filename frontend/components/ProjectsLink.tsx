"use client";
/**
 * ProjectsLink.tsx - the "Projects" link of the top bar. On a phone it shows only to a signed-in learner: the page needs sign-in, and beside the
 * wider "Sign in" button the link would not fit. It is its own component because it reads who is signed in, and Header.tsx also exports
 * constants that pages rendered on the server import.
 */
import Link from "next/link";
import { useAuth } from "@/lib/authStore";

export function ProjectsLink({ className }: { className: string }) {
  const signedIn = useAuth((s) => s.status === "signedIn");
  return <Link className={`${className} ${signedIn ? "" : "hidden sm:inline-block"}`} href="/projects">Projects</Link>;
}
