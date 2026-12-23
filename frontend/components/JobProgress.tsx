"use client";
/**
 * JobProgress.tsx - live progress of one background job: a stepper, elapsed time, and clear failure states.
 * Why: planning a roadmap takes minutes. The learner sees which step is running (polled from GET /jobs/{id}), can leave and come back,
 * and on failure gets plain words plus a button to try again (and a link to Settings when the key is the problem).
 * The button depends on the job's kind as the server reports it: a planning job is retried, any other job is started again by the caller.
 */
import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertTriangle, Check, Loader2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { getJob, retryJob } from "@/lib/api";
import { failedJobAction, failureHelp, needsNewKey, pollInterval, stepIndex, type Step } from "@/lib/jobs";
import { llmHeaders, useSettings } from "@/lib/settings";

type Props = {
  jobId: string; steps: Step[]; onDone?: () => void; onRetry?: (newJobId: string) => void;
  again?: { label: string; start: () => Promise<{ job_id: string }> };       // starts the same work afresh, for jobs that are not planning
  title?: string;                                                            // given: show one line with this name instead of the list of steps
};

export function JobProgress({ jobId, steps, onDone, onRetry, again, title }: Props) {
  const [started] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());
  const job = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => getJob(jobId),
    refetchInterval: (q) => pollInterval(q.state.data, (Date.now() - started) / 1000),
  });
  const status = job.data?.status;
  const action = job.data ? failedJobAction(job.data.kind, Boolean(again)) : "none";
  const retry = useMutation({
    mutationFn: async () => (action === "again" ? again!.start() : retryJob(jobId, llmHeaders(useSettings.getState()))),
    onSuccess: (r) => onRetry?.(r.job_id),
  });

  useEffect(() => { if (status === "done") onDone?.(); }, [status, onDone]);
  useEffect(() => {
    if (status === "done" || status === "failed" || status === "needs_key") return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [status]);

  if (job.isError) return <p role="alert" className="rounded-lg border border-line bg-panel p-4">{job.error.message}</p>;
  if (!job.data) return <p role="status" className="text-muted">Starting…</p>;

  const j = job.data;
  const current = stepIndex(j, steps);
  const failed = j.status === "failed" || j.status === "needs_key";
  // count from when the job began, so a page opened later shows the real waiting time
  const age = now - Date.parse(j.created_at);
  const seconds = Math.max(0, Math.round((age >= 0 && age < 3_600_000 ? age : now - started) / 1000));
  const clockText = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

  return (
    <div>
      {title !== undefined ? (!failed && j.status !== "done" && (
        <p role="status" className="flex items-center gap-2 text-sm"><Loader2 size={16} className="shrink-0 animate-spin" aria-hidden />
          <span><b>{title}</b>: {steps[Math.min(current, steps.length - 1)]!.label} · {clockText}. You can close this page and come back.</span></p>
      )) : <ol className="space-y-3" aria-label="Progress">
        {steps.map((s, i) => {
          const done = i < current, active = i === current && !failed && j.status !== "done";
          return (
            <li key={s.id} className="flex items-center gap-3" aria-current={active ? "step" : undefined}>
              <span className={`grid size-7 place-items-center rounded-full border-2 text-xs ${done ? "border-ok bg-ok/20" : active ? "border-accent bg-accent/20" : "border-line"} ${i === current && failed ? "border-bad" : ""}`}>
                {done ? <Check size={16} aria-label="done" /> : active ? <Loader2 size={16} className="animate-spin" aria-label="in progress" /> : i === current && failed ? <AlertTriangle size={14} aria-label="stopped" /> : i + 1}
              </span>
              <span className={done || active ? "" : "text-muted"}>{s.label}</span>
            </li>
          );
        })}
      </ol>}
      {title === undefined && !failed && j.status !== "done" && <p className="mt-4 text-sm text-muted" role="status">Working for {clockText}. This usually takes a few minutes; you can leave this page and come back.</p>}
      {failed && (
        <div role="alert" className={`${title === undefined ? "mt-5 " : ""}rounded-xl border border-bad/50 bg-bad/10 p-4`}>
          <p className="font-semibold">{title === undefined ? "The job stopped." : `${title} stopped.`}</p>
          <p className="mt-1 text-sm">{failureHelp(j)}</p>
          {j.error && failureHelp(j) !== j.error && <p className="mt-2 text-xs text-muted">Details from the server: {j.error}</p>}
          <div className="mt-3 flex gap-3">
            {needsNewKey(j) && <Link href="/settings" className="btn-primary">Open Settings</Link>}
            {action !== "none" && <button type="button" onClick={() => retry.mutate()} disabled={retry.isPending} className="btn-secondary disabled:opacity-50">{action === "again" ? again!.label : "Retry"}</button>}
          </div>
          {retry.isError && <p className="mt-2 text-sm text-bad">{retry.error.message}</p>}
        </div>
      )}
    </div>
  );
}
