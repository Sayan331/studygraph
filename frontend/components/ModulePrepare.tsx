"use client";
/**
 * ModulePrepare.tsx - "Prepare this module": a button; pressing it first shows the most Supadata credits the
 * preparation can spend and what is left of this roadmap's budget; only "Start" begins the job; then live progress.
 * Why: finding videos for a module can spend scarce transcript credits, so nothing starts without the learner seeing the cost.
 * The running job id is kept in sessionStorage so leaving the page and coming back shows the same progress.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Wand2 } from "lucide-react";
import Link from "next/link";
import { useState, useSyncExternalStore } from "react";
import { JobProgress } from "./JobProgress";
import { getPrepareEstimate, prepareModule } from "@/lib/api";
import { PREPARE_STEPS } from "@/lib/jobs";
import { llmHeaders, MissingKeyError, useSettings } from "@/lib/settings";

type Props = { roadmapId: string; moduleId: string; title: string; concepts: number };

const jobKey = (roadmapId: string, moduleId: string) => `studygraph.prepare.${roadmapId}.${moduleId}`;
const noop = () => () => {};

export function ModulePrepare({ roadmapId, moduleId, title, concepts }: Props) {
  const qc = useQueryClient();
  const saved = useSyncExternalStore(noop, () => sessionStorage.getItem(jobKey(roadmapId, moduleId)), () => null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [choosing, setChoosing] = useState(false);
  const activeJob = jobId ?? saved;
  const estimate = useQuery({ queryKey: ["prepare-estimate", roadmapId, moduleId], queryFn: () => getPrepareEstimate(roadmapId, moduleId), enabled: choosing && !activeJob });
  const start = useMutation({
    mutationFn: () => prepareModule(roadmapId, moduleId, llmHeaders(useSettings.getState())),
    onSuccess: (r) => { sessionStorage.setItem(jobKey(roadmapId, moduleId), r.job_id); setJobId(r.job_id); setChoosing(false); },
  });
  const finish = () => {
    sessionStorage.removeItem(jobKey(roadmapId, moduleId));
    void qc.invalidateQueries({ queryKey: ["path", roadmapId] });
    void qc.invalidateQueries({ queryKey: ["roadmap", roadmapId] });
  };

  const e = estimate.data;
  return (
    <div className="rounded-2xl border border-dashed border-[#6f7fc4] bg-panel p-4" role="group" aria-label={`Prepare module: ${title}`}>
      <p className="text-sm"><b>Not prepared yet.</b> {concepts} concepts are waiting for their videos and study order.</p>
      {activeJob ? (
        <div className="mt-4"><JobProgress jobId={activeJob} steps={PREPARE_STEPS} onDone={finish} onRetry={(id) => { sessionStorage.setItem(jobKey(roadmapId, moduleId), id); setJobId(id); }} /></div>
      ) : !choosing ? (
        <button type="button" onClick={() => setChoosing(true)} className="mt-3 inline-flex items-center gap-2 rounded-full bg-accent px-4 py-2 text-sm font-semibold text-black"><Wand2 size={16} aria-hidden />Prepare this module</button>
      ) : (
        <div className="mt-3" role="status" aria-live="polite">
          {estimate.isLoading && <p className="text-sm text-muted">Checking the cost…</p>}
          {estimate.isError && <p role="alert" className="text-sm text-bad">{estimate.error.message}</p>}
          {e && (
            <>
              <p className="text-sm">This can use <b>up to {e.max_credits} transcript credit{e.max_credits === 1 ? "" : "s"}</b>. Often it uses none, because videos StudyGraph already collected are reused.</p>
              <p className="mt-1 text-sm text-muted">This roadmap has {e.roadmap_credits_left} of {e.roadmap_credit_cap} credits left; {e.cycle_credits_left} remain in this month&apos;s shared allowance.
                {e.max_credits === 0 && " With no credits left, concepts get articles or short notes instead of videos."}</p>
              {e.already_prepared && <p className="mt-1 text-sm text-ok">This module is already prepared.</p>}
            </>
          )}
          <div className="mt-3 flex flex-wrap gap-3">
            <button type="button" disabled={!e || start.isPending} onClick={() => start.mutate()} className="inline-flex items-center gap-2 rounded-full bg-accent px-4 py-2 text-sm font-semibold text-black disabled:opacity-40">
              {start.isPending && <Loader2 size={16} className="animate-spin" aria-hidden />}Start</button>
            <button type="button" onClick={() => setChoosing(false)} className="rounded-full border border-line px-4 py-2 text-sm">Cancel</button>
          </div>
          {start.isError && <p role="alert" className="mt-2 text-sm text-bad">{start.error instanceof MissingKeyError ? <>Add your API key in <Link href="/settings" className="underline">Settings</Link> first.</> : start.error.message}</p>}
        </div>
      )}
    </div>
  );
}
