"use client";
/**
 * MyRoadmaps.tsx - the list on the "My roadmaps" page (GET /roadmaps): one card per roadmap with status, date, prepared modules and progress.
 * Why: now that a learner's work lives on the server, so there must be a way back to it. With no roadmaps yet the page points at the two ways
 * in: build one, or look at the sample first. The whole card is one link (a stretched link on the title), so the tap target is large on a phone.
 */
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { SAMPLE_ROADMAP_ID } from "./Header";
import { listRoadmaps } from "@/lib/api";
import { isRunning, jobLine } from "@/lib/jobs";
import { createdLabel, modulesLine, statusInfo, type Tone } from "@/lib/myRoadmaps";
import type { RoadmapListItem } from "@/lib/schemas";

const TONE: Record<Tone, string> = { ok: "border-accent/60 text-accent-text", bad: "border-bad/60 text-bad", neutral: "border-line-strong text-muted" };

function RoadmapCard({ r }: { r: RoadmapListItem }) {
  const status = statusInfo(r.status);
  const date = createdLabel(r.created_at);
  return (
    <li className="card group relative flex flex-col gap-4 p-5 transition-colors focus-within:border-white/40 hover:border-white/30">
      <div className="flex items-center justify-between gap-3 text-xs">
        <span className={`rounded-full border-[0.8px] px-2.5 py-1 ${TONE[status.tone]}`}>{status.label}</span>
        {date && <time dateTime={r.created_at} className="text-muted">Created {date}</time>}
      </div>
      <h2 className="text-xl font-medium first-letter:uppercase leading-snug tracking-[-0.02em]">
        <Link href={r.curated ? `/c/${r.id}` : `/r/${r.id}`} className="outline-none after:absolute after:inset-0 after:rounded-3xl focus-visible:after:outline focus-visible:after:outline-2 focus-visible:after:outline-offset-2 focus-visible:after:outline-white">{r.title}</Link>
      </h2>
      <p className="text-sm text-muted">{r.curated ? `Curated · ${r.modules} modules` : modulesLine(r.prepared_modules, r.modules)}</p>
      {r.latest_job && r.latest_job.status !== "done" && <p className={`text-sm ${isRunning(r.latest_job) ? "text-accent-text" : "text-bad"}`}>{jobLine(r.latest_job)}</p>}
      <div className="mt-auto">
        <div role="progressbar" aria-label={`Progress in ${r.title}`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={r.percent} className="h-1.5 overflow-hidden rounded-full bg-white/10">
          <div className="h-full rounded-full bg-accent" style={{ width: `${r.percent}%` }} />
        </div>
        <p className="mt-2 text-sm">{r.done} of {r.concepts} concept{r.concepts === 1 ? "" : "s"} done · {r.percent}%</p>
      </div>
    </li>
  );
}

export function MyRoadmaps() {
  const q = useQuery({ queryKey: ["roadmaps"], queryFn: listRoadmaps });             // JobBanner keeps this fresh while work is running
  if (q.isPending) return <p role="status" className="text-muted">Loading your roadmaps…</p>;
  if (q.isError) return (
    <div role="alert" className="card p-5">
      <p>{q.error.message}</p>
      <button type="button" onClick={() => void q.refetch()} className="btn-secondary btn-sm mt-3">Try again</button>
    </div>
  );
  const list = q.data.roadmaps;
  if (list.length === 0) return (
    <div className="card p-8 text-center" data-testid="empty-roadmaps">
      <h2 className="text-2xl font-normal tracking-[-0.03em]">No roadmaps yet</h2>
      <p className="mx-auto mt-2 max-w-md text-muted">Give StudyGraph a topic and it plans the concepts and finds the video minutes for each one. Want to look around first? The sample is a finished roadmap.</p>
      <div className="mt-6 flex flex-wrap justify-center gap-3">
        <Link href="/new" className="btn-primary">Build your roadmap</Link>
        <Link href={`/r/${SAMPLE_ROADMAP_ID}`} className="btn-secondary">Open the sample</Link>
      </div>
    </div>
  );
  return (
    <>
      <div className="mb-5 flex justify-end"><Link href="/new" className="btn-primary btn-sm">Build a new roadmap</Link></div>
      <ul className="grid gap-4 sm:grid-cols-2" aria-label="Your roadmaps">{list.map((r) => <RoadmapCard key={r.id} r={r} />)}</ul>
    </>
  );
}
