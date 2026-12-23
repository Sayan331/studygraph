"use client";
/**
 * JobBanner.tsx - a small box on every page, for a signed-in learner, that points to work in progress or work that recently stopped.
 * Why: a job keeps running on the server after the tab is closed. Coming back to the front page, the learner must be able to find it.
 * It is not shown on the page that already shows that job. A stopped job can be dismissed (remembered in this browser only).
 */
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Loader2, X } from "lucide-react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { listRoadmaps } from "@/lib/api";
import { useAuth } from "@/lib/authStore";
import { announcedJobs, isRunning, jobLine } from "@/lib/jobs";

const DISMISSED = "studygraph.dismissed-jobs";

function readDismissed(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(DISMISSED) ?? "[]");
    return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

export function JobBanner() {
  const signedIn = useAuth((s) => s.status === "signedIn");
  const pathname = usePathname();
  const onNewPage = useSearchParams().get("job");
  const [now] = useState(() => Date.now());
  const [dismissed, setDismissed] = useState<string[] | null>(null);
  const q = useQuery({
    queryKey: ["roadmaps"], queryFn: listRoadmaps, enabled: signedIn,
    refetchInterval: (query) => (query.state.data?.roadmaps.some((r) => r.latest_job && isRunning(r.latest_job)) ? 5000 : false),
  });
  const { refetch } = q;
  useEffect(() => { if (signedIn) void refetch(); }, [pathname, signedIn, refetch]);      // moving between pages looks again

  if (!signedIn || !q.data) return null;
  const hidden = dismissed ?? readDismissed();                                            // data exists only in the browser, so reading here is safe
  const items = announcedJobs(q.data.roadmaps, now, hidden).filter((r) => pathname !== `/r/${r.id}` && !(pathname === "/new" && onNewPage === r.latest_job.id));
  const first = items[0];
  if (!first) return null;
  const running = isRunning(first.latest_job);
  const dismiss = () => {
    const next = [...hidden, first.latest_job.id].slice(-50);
    localStorage.setItem(DISMISSED, JSON.stringify(next));
    setDismissed(next);
  };

  return (
    <aside aria-label="Your work in progress" className="fixed inset-x-3 bottom-3 z-20 flex items-start gap-3 rounded-2xl border border-line-strong bg-panel p-3 text-sm shadow-[0_8px_30px_rgba(0,0,0,.5)] sm:left-auto sm:w-96">
      {running ? <Loader2 size={18} className="mt-0.5 shrink-0 animate-spin text-accent-text" aria-hidden /> : <AlertTriangle size={18} className="mt-0.5 shrink-0 text-bad" aria-hidden />}
      <div className="min-w-0 flex-1">
        <p className="truncate font-medium">{first.title}</p>
        <p className="text-muted">{jobLine(first.latest_job)}</p>
        <p className="mt-1"><Link href={`/r/${first.id}`} className="underline hover:text-white">Open it</Link>
          {items.length > 1 && <> · <Link href="/roadmaps" className="underline hover:text-white">{items.length - 1} more</Link></>}</p>
      </div>
      {!running && <button type="button" onClick={dismiss} aria-label="Dismiss this message" className="rounded-full p-1 text-muted hover:bg-panel2"><X size={16} aria-hidden /></button>}
    </aside>
  );
}
