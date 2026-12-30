"use client";
import Link from "next/link";
import { useAuth } from "@/lib/authStore";
import { useHealth } from "@/lib/health";

export function ProjectsLink({ className }: { className: string }) {
  const signedIn = useAuth((s) => s.status === "signedIn");
  const on = useHealth().data?.projects === true;
  if (!on) return null;
  return <Link className={`${className} ${signedIn ? "" : "hidden sm:inline-block"}`} href="/projects">Projects</Link>;
}
