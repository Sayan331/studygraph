"use client";
/**
 * Footer.tsx - links plus a small backend status line (GET /health), so a visitor can tell whether the API is awake.
 */
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { API_URL } from "@/lib/config";

type Health = { status: string; commit: string | null };

export function Footer() {
  const health = useQuery({ queryKey: ["health"], retry: false, queryFn: async (): Promise<Health> => { const r = await fetch(`${API_URL}/health`); if (!r.ok) throw new Error("down"); return r.json(); } });
  return (
    <footer className="border-t border-white/10">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-3 px-4 py-8 text-sm text-[#9aa6d6] sm:px-6">
        <span className="font-bold text-white">StudyGraph</span>
        <Link href="/new" className="hover:text-white">Build a roadmap</Link>
        <Link href="/settings" className="hover:text-white">Settings</Link>
        <a href="#how" className="hover:text-white">How it works</a>
        <p role="status" className="ml-auto flex items-center gap-2">
          <span aria-hidden className={`size-2 rounded-full ${health.isSuccess ? "bg-ok" : health.isError ? "bg-bad" : "bg-muted"}`} />
          {health.isLoading ? "Checking the server…" : health.isSuccess ? `Server online · version ${health.data.commit?.slice(0, 7) ?? "unknown"}` : "Server not reachable right now"}
        </p>
      </div>
    </footer>
  );
}
