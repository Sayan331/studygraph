"use client";
/**
 * ModulePrepare.tsx - "Prepare this module": a button; pressing it first shows the most Supadata credits the
 * preparation can spend and what is left of this roadmap's budget; only "Start" begins the job; then live progress.
 * Why: finding videos for a module can spend scarce transcript credits, so nothing starts without the learner seeing the cost.
 * A job already running or stopped for this module comes from the server with the roadmap, so it is found again after closing the tab.
 * On the public sample (`readOnly`) nothing can be prepared: it says so instead of showing the button (the server refuses it anyway).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Wand2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { JobProgress } from "./JobProgress";
import { getPrepareEstimate, getRoadmap, prepareModule } from "@/lib/api";
import { PREPARE_STEPS } from "@/lib/jobs";
import { llmHeaders, MissingKeyError, useSettings } from "@/lib/settings";

type Props = { roadmapId: string; moduleId: string; title: string; concepts: number; readOnly?: boolean };

export function ModulePrepare({ roadmapId, moduleId, title, concepts, readOnly = false }: Props) {
  const qc = useQueryClient();
  const [jobId, setJobId] = useState<string | null>(null);
  const [choosing, setChoosing] = useState(false);
  const latest = useQuery({ queryKey: ["roadmap", roadmapId], queryFn: () => getRoadmap(roadmapId), enabled: !readOnly }).data?.latest_job;
  const onServer = latest && latest.module_id === moduleId && latest.kind !== "regenerate_node" && latest.status !== "done" ? latest.id : null;
  const activeJob = jobId ?? onServer;
  const follow = (id: string) => {                                   // a job was just started: the rest of the site should know about it
    setJobId(id);
    void qc.invalidateQueries({ queryKey: ["roadmap", roadmapId] });
    void qc.invalidateQueries({ queryKey: ["roadmaps"] });
  };
  const estimate = useQuery({ queryKey: ["prepare-estimate", roadmapId, moduleId], queryFn: () => getPrepareEstimate(roadmapId, moduleId), enabled: choosing && !activeJob });
  const start = useMutation({
    mutationFn: () => prepareModule(roadmapId, moduleId, llmHeaders(useSettings.getState())),
    onSuccess: (r) => { follow(r.job_id); setChoosing(false); },
  });
  const finish = () => {
    void qc.invalidateQueries({ queryKey: ["roadmaps"] });
    void qc.invalidateQueries({ queryKey: ["path", roadmapId] });
    void qc.invalidateQueries({ queryKey: ["roadmap", roadmapId] });
    void qc.invalidateQueries({ queryKey: ["stage", roadmapId] });
  };

  const e = estimate.data;
  if (readOnly) return <p className="rounded-3xl border border-dashed border-line-strong bg-panel p-5 text-sm text-muted">This module of the read-only sample is not prepared. Build your own roadmap to prepare modules.</p>;
  return (
    <div className="rounded-3xl border border-dashed border-line-strong bg-panel p-5" role="group" aria-label={`Prepare module: ${title}`}>
      <p className="text-sm"><b>Not prepared yet.</b> {concepts === 1 ? "1 concept is waiting for its" : `${concepts} concepts are waiting for their`} videos and study order.</p>
      {activeJob ? (
        <div className="mt-4"><JobProgress key={activeJob} jobId={activeJob} steps={PREPARE_STEPS} onDone={finish}
          again={{ label: "Prepare again", start: () => prepareModule(roadmapId, moduleId, llmHeaders(useSettings.getState())) }}
          onRetry={follow} /></div>
      ) : !choosing ? (
        <button type="button" onClick={() => setChoosing(true)} className="mt-3 inline-flex items-center gap-2 btn-primary btn-sm"><Wand2 size={16} aria-hidden />Prepare this module</button>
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
            <button type="button" disabled={!e || start.isPending} onClick={() => start.mutate()} className="inline-flex items-center gap-2 btn-primary btn-sm disabled:opacity-40">
              {start.isPending && <Loader2 size={16} className="animate-spin" aria-hidden />}Start</button>
            <button type="button" onClick={() => setChoosing(false)} className="btn-secondary btn-sm">Cancel</button>
          </div>
          {start.isError && <p role="alert" className="mt-2 text-sm text-bad">{start.error instanceof MissingKeyError ? <>Add your API key in <Link href="/settings" className="underline">Settings</Link> first.</> : start.error.message}</p>}
        </div>
      )}
    </div>
  );
}
