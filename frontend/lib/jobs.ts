/**
 * jobs.ts - turning a job row from the backend into words and steps a learner can follow.
 * Why: the backend reports `stage` names like "market_analyst" and error kinds like "quota_exhausted"; this file is the one place that
 * translates them, so the screens stay simple and the wording is easy to review.
 */
import type { JobStatus, LatestJob, RoadmapListItem } from "./schemas";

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

/** "Find a video for this concept". */
export const FIND_VIDEO_STEPS: Step[] = [{ id: "fill", match: "filling", label: "Looking for a video (this can use a Supadata credit)" }];

/** Planning the subjects of a roadmap one after another, then the part for the learner's job and projects. */
export const BUILD_STEPS: Step[] = [
  { id: "starting", label: "Getting ready" },
  { id: "profiler", label: "Understanding your background" },
  { id: "market_analyst", label: "Checking what interviewers ask" },
  { id: "planning", match: "plann", label: "Planning your subjects" },
  { id: "fitting", match: "fitting", label: "Fitting it to your job and projects" },
];

/** The notes of one stage, written when it is first opened. */
export const NOTES_STEPS: Step[] = [{ id: "writing", label: "Writing the notes of this stage" }];

export const stepsFor = (kind: string): Step[] =>
  kind === "generate" ? PLAN_STEPS : kind === "regenerate_node" ? FIND_VIDEO_STEPS : kind === "build_stages" ? BUILD_STEPS
    : kind === "write_notes" ? NOTES_STEPS : PREPARE_STEPS;

export const isRunning = (job: Pick<JobStatus, "status">): boolean => job.status === "queued" || job.status === "running";

/** What the job is doing, in a few words; `name` is the module's or concept's title when it is known. */
export function jobName(kind: string, name?: string): string {
  if (kind === "generate") return "Planning your roadmap";
  if (kind === "regenerate_node") return name ? `Looking for a video: ${name}` : "Looking for a video";
  if (kind === "build_stages") return "Planning your subjects";
  if (kind === "write_notes") return "Writing notes";
  return name ? `Preparing "${name}"` : "Preparing a module";
}

/** One line for a card or banner: "Planning, step 2 of 4", or "Stopped: Retry" with the button the learner will find. */
export function jobLine(job: Pick<LatestJob, "kind" | "status" | "stage">): string {
  const again = job.kind === "generate" ? "Retry" : job.kind === "build_stages" ? "Continue"
    : job.kind === "regenerate_node" || job.kind === "write_notes" ? "Try again" : "Prepare again";
  if (!isRunning(job)) return `Stopped: ${again}`;
  const steps = stepsFor(job.kind);
  const word = job.kind === "generate" ? "Planning" : job.kind === "regenerate_node" ? "Looking for a video" : job.kind === "build_stages" ? "Planning your subjects"
    : job.kind === "write_notes" ? "Writing notes" : "Preparing a module";
  return steps.length === 1 ? word : `${word}, step ${stepIndex(job, steps) + 1} of ${steps.length}`;
}

/** A stopped job older than this is no longer announced across the site (it is still on the roadmap itself). */
export const ANNOUNCE_STOPPED_DAYS = 7;

/** Roadmaps worth announcing: work in progress first, then recently stopped work the learner has not dismissed. */
export function announcedJobs(roadmaps: RoadmapListItem[], now: number, dismissed: readonly string[]): (RoadmapListItem & { latest_job: LatestJob })[] {
  const withJob = roadmaps.filter((r): r is RoadmapListItem & { latest_job: LatestJob } => r.latest_job !== null && r.latest_job.status !== "done");
  const running = withJob.filter((r) => isRunning(r.latest_job));
  const stopped = withJob.filter((r) => !isRunning(r.latest_job) && !dismissed.includes(r.latest_job.id)
    && now - Date.parse(r.latest_job.updated_at) < ANNOUNCE_STOPPED_DAYS * 86_400_000);
  return [...running, ...stopped];
}
