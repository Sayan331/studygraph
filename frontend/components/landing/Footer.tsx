"use client";
/**
 * Footer.tsx - name, a line about the product, links, and a small backend status line (GET /health) so a visitor can tell whether the API is awake.
 */
import Link from "next/link";
import { useHealth } from "@/lib/health";

const link = "text-muted transition-colors hover:text-white";

export function Footer() {
  const health = useHealth();
  return (
    <footer className="border-t-[0.8px] border-line">
      <div className="mx-auto grid max-w-6xl gap-10 px-5 py-14 sm:px-8 md:grid-cols-[1.4fr_1fr_1fr]">
        <div><p className="text-xl font-medium tracking-[-0.04em]">StudyGraph</p><p className="mt-3 max-w-xs text-sm leading-relaxed text-muted">Interview-ready study roadmaps with the exact video minutes that teach each concept.</p></div>
        <nav aria-label="Footer" className="flex flex-col gap-3 text-[15px]"><Link className={link} href="/new">Build a roadmap</Link><Link className={link} href="/samples">Sample roadmaps</Link><a className={link} href="#how">How it works</a><a className={link} href="#hood">Under the hood</a></nav>
        <div className="flex flex-col gap-3 text-[15px]"><Link className={link} href="/settings">Settings</Link>
          <p role="status" className="flex items-center gap-2 text-sm text-muted">
            <span aria-hidden className={`size-2 rounded-full ${health.isSuccess ? "bg-ok" : health.isError ? "bg-bad" : "bg-muted"}`} />
            {health.isLoading ? "Checking the server…" : health.isSuccess ? `Server online · version ${health.data.commit?.slice(0, 7) ?? "unknown"}` : "Server not reachable right now"}
          </p>
        </div>
      </div>
    </footer>
  );
}
