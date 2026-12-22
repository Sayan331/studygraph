/**
 * jobs.ts - turning a job row from the backend into words and steps a learner can follow.
 * Why: the backend reports `stage` names like "market_analyst" and error kinds like "quota_exhausted"; this file is the one place that
 * translates them, so the screens stay simple and the wording is easy to review.
 */
import type { JobStatus } from "./schemas";

export type Step = { id: string; label: string; match?: string };      // `match`: the step is current while the stage text contains it

/** The planning job (`generate`): profiler -> market -> outline and details -> saved. */
export const PLAN_STEPS: Step[] = [
  { id: "profiler", label: "Understanding your background" },
  { id: "market_analyst", label: "Checking what interviewers ask" },
  { id: "architect", label: "Designing the concept graph" },
  { id: "saving", label: "Saving your roadmap" },
];

/** Index of the step in progress (all steps done = steps.length). */
export function stepIndex(job: Pick<JobStatus, "status" | "stage">, steps: Step[]): number {
  if (job.status === "done") return steps.length;
  const i = steps.findIndex((s) => s.id === job.stage || (s.match !== undefined && (job.stage ?? "").includes(s.match)));
  return i < 0 ? 0 : i;
}

/** The one-module preparation job (stage text looks like "module 1/1: resolving"). */
export const PREPARE_STEPS: Step[] = [
  { id: "resolve", match: "resolving", label: "Finding the best video segments" },
  { id: "fill", match: "filling", label: "Filling gaps with articles or notes" },
  { id: "build", match: "building", label: "Putting the concepts in study order" },
];

export function pollInterval(job: Pick<JobStatus, "status"> | undefined, ageSeconds: number): number | false {
  if (!job || job.status === "queued" || job.status === "running") return ageSeconds < 10 ? 1500 : 3000;
  return false;
}

const KIND_HELP: Record<string, string> = {
  quota_exhausted: "The free quota for your key is used up for now. It resets on its own (the message says roughly when); try again then, or use another key.",
  auth: "The provider rejected your key. Check it in Settings, then try again.",
  timeout: "The model took too long to answer. Trying again usually works.",
  deadline: "This took longer than the time limit. What was finished is kept; trying again continues from there.",
  unavailable: "The model is overloaded right now. Try again in a minute.",
};

export function failureHelp(job: Pick<JobStatus, "error" | "error_kind">): string {
  const help = job.error_kind ? KIND_HELP[job.error_kind] : undefined;
  return help ?? job.error ?? "Something went wrong.";
}

/**
 * What to offer after a failed job. Only planning (`generate`) can be retried: the server's retry plans the roadmap again. Any other job is
 * started again from its own route ("again"), which keeps finished work; with no way to start it again, there is no button.
 */
export function failedJobAction(kind: string, canStartAgain: boolean): "retry" | "again" | "none" {
  if (kind === "generate") return "retry";
  return canStartAgain ? "again" : "none";
}

export function needsNewKey(job: Pick<JobStatus, "status" | "error_kind">): boolean {
  return job.status === "needs_key" || job.error_kind === "auth";
}
