/**
 * schemas.ts - the shapes of API replies, checked at runtime with zod.
 * Why: TypeScript types vanish when the app runs; if the backend changes a field, zod fails loudly at the boundary instead of a
 * component crashing later with "undefined". One schema per endpoint we call. Mirrors backend/app/schemas and app/api/models.py.
 */
import { z } from "zod";

export const modelOption = z.object({ id: z.string(), label: z.string(), thinking: z.boolean(), note: z.string(), cost_hint: z.string().default("") });
export const providerModels = z.object({ default_cheap: z.string(), default_strong: z.string(), live_verified: z.boolean().default(true), models: z.array(modelOption) });
export const modelsView = z.object({ providers: z.record(z.string(), providerModels), thinking_levels: z.array(z.string()) });
export type ModelsView = z.infer<typeof modelsView>;
export type ProviderModels = z.infer<typeof providerModels>;

export const keyTestResult = z.object({
  ok: z.boolean(), provider: z.string(), model: z.string(), reply: z.string(), tokens_in: z.number(), tokens_out: z.number(), seconds: z.number(),
});
export type KeyTestResult = z.infer<typeof keyTestResult>;

export const goals = ["placement", "job_switch", "curiosity"] as const;
export type Goal = (typeof goals)[number];

/** What the learner types (mirrors backend `Intake`; `answers` are the profiler's follow-up answers). */
export type Intake = {
  topics: string[]; goal: Goal; target_role: string; background: string; weekly_hours: number; deadline_days: number | null;
  preferred_channels: string[]; known_topics: string[]; answers: { question: string; answer: string }[];
};

/** GET /me: who the server thinks you are and whether you may start work (the invite list). */
export const me = z.object({ email: z.string().nullable(), email_verified: z.boolean(), invited: z.boolean() });
export type Me = z.infer<typeof me>;

export const profilerQuestions = z.object({ questions: z.array(z.string()) });
export const roadmapCreated = z.object({ roadmap_id: z.string(), job_id: z.string() });
export type RoadmapCreated = z.infer<typeof roadmapCreated>;

export const jobStatus = z.object({
  id: z.string(), roadmap_id: z.string(), kind: z.string(), status: z.enum(["queued", "running", "needs_key", "done", "failed"]),
  stage: z.string().nullable(), counts: z.record(z.string(), z.unknown()), error: z.string().nullable(), error_kind: z.string().nullable(),
  created_at: z.string(), updated_at: z.string(),
});
export type JobStatus = z.infer<typeof jobStatus>;

// ---------------------------------------------------------------- roadmap and path views (GET /roadmaps/{id}, GET /roadmaps/{id}/path)

/** The newest job of a roadmap, sent with it (and in the list) so a new tab or another device can find it. */
export const latestJob = z.object({
  id: z.string(), kind: z.string(), status: z.enum(["queued", "running", "needs_key", "done", "failed"]), stage: z.string().nullable().default(null),
  module_id: z.string().nullable().default(null), concept_id: z.string().nullable().default(null), updated_at: z.string(),
});
export type LatestJob = z.infer<typeof latestJob>;

export const interviewQuestion = z.object({ question: z.string(), follow_ups: z.array(z.string()), strong_answer_includes: z.array(z.string()) });

/** One thing to do for a concept: a quick check, an exercise, a task or a project. */
export const practiceItem = z.object({
  type: z.enum(["quick_check", "exercise", "task", "project"]), title: z.string(), instructions: z.string(), minutes: z.number(),
  url: z.string().nullable().optional(), expected_result: z.string().nullable().optional(), hint: z.string().nullable().optional(),
});
export type PracticeItem = z.infer<typeof practiceItem>;

export const concept = z.object({
  id: z.string(), slug: z.string(), title: z.string(), module_id: z.string(), level: z.enum(["foundation", "core", "advanced"]),
  description: z.string(), why_it_matters: z.string(), relates_to_summary: z.string(), key_terms: z.array(z.string()),
  interview_questions: z.array(interviewQuestion), est_minutes: z.number().nullable(), market_weight: z.number().nullable().optional(),
  practice: z.array(practiceItem).optional(),          // the ordinary roadmap page; the stage screens get theirs beside the roadmap
});
export type Concept = z.infer<typeof concept>;

/** This learner's progress in one roadmap. Defaults let an older server's reply (no progress fields) parse as "nothing done". */
export const progressSummary = z.object({ done: z.number().default(0), total: z.number().default(0), percent: z.number().default(0), done_concept_ids: z.array(z.string()).default([]) });
export type ProgressSummary = z.infer<typeof progressSummary>;
const noProgress = { done: 0, total: 0, percent: 0, done_concept_ids: [] };

export const roadmapView = z.object({
  id: z.string(), title: z.string(), topics: z.array(z.string()), status: z.string(),
  learner_profile: z.object({ feasibility_note: z.string().optional(), total_hours: z.number().nullable().optional(), target_depth: z.string().optional() }).passthrough().nullable(),
  modules: z.array(z.object({ id: z.string(), title: z.string(), position: z.number() })),
  concepts: z.array(concept),
  edges: z.array(z.object({ source: z.string(), target: z.string(), kind: z.string() })),
  study_order: z.array(z.string()),
  progress: progressSummary.default(noProgress),
  latest_job: latestJob.nullable().default(null),
  is_sample: z.boolean().default(false),         // the public read-only sample: nothing on it can be changed except your own ticks
});
export type RoadmapView = z.infer<typeof roadmapView>;

export const segment = z.object({
  youtube_id: z.string(), start_s: z.number(), end_s: z.number(), score: z.number().optional(), coverage: z.number().optional(), summary: z.string(),
  whole: z.boolean().optional(),          // a curated video to watch from start to end (curated videos carry no score or coverage)
  role: z.string(), low_confidence: z.boolean().optional(), ref: z.string(), shared_with: z.array(z.string()).optional(),
});
export type Segment = z.infer<typeof segment>;

export const fallbackItem = z.object({ kind: z.enum(["article", "note"]), title: z.string(), url: z.string(), domain: z.string().default(""), section: z.string(), summary: z.string(),
  source: z.string().optional(),         // "prepared" = part of a prepared subject, written with it
});
export type FallbackItem = z.infer<typeof fallbackItem>;

export const pathStep = z.object({
  position: z.number(), concept_id: z.string(), concept_slug: z.string(), concept_title: z.string(), module_id: z.string(), level: z.string(),
  est_minutes: z.number().nullable(), gap: z.boolean(), built: z.boolean(), done: z.boolean().default(false), why_next: z.string(), watch_minutes: z.number(), time_note: z.string(),
  study_minutes: z.number().default(0), time_is_estimate: z.boolean().default(false), time_label: z.string().default(""),
  segments: z.array(segment), fallback: z.array(fallbackItem),
  videos: z.record(z.string(), z.object({ youtube_id: z.string(), title: z.string(), channel_title: z.string(), duration_s: z.number().nullable().optional() })),
});
export type PathStep = z.infer<typeof pathStep>;

export const prepareEstimate = z.object({
  steps: z.number(), already_prepared: z.boolean(), max_credits: z.number(), roadmap_credits_left: z.number(), roadmap_credit_cap: z.number(), cycle_credits_left: z.number(),
});
export type PrepareEstimate = z.infer<typeof prepareEstimate>;

export const pathView = z.object({ roadmap_id: z.string(), steps: z.array(pathStep), progress: progressSummary.default(noProgress) });
export type PathView = z.infer<typeof pathView>;

/** The PUT /roadmaps/{id}/progress/{concept_id} answer: what was saved plus the roadmap's new totals. */
export const progressSaved = z.object({ concept_id: z.string(), done: z.boolean(), updated_at: z.string(), progress: progressSummary });
export type ProgressSaved = z.infer<typeof progressSaved>;

/** One card on the "My roadmaps" page. */
export const roadmapListItem = z.object({
  id: z.string(), title: z.string(), topics: z.array(z.string()), status: z.string(), created_at: z.string(),
  modules: z.number(), prepared_modules: z.number(), concepts: z.number(), done: z.number(), percent: z.number(),
  latest_job: latestJob.nullable().default(null),
  curated: z.boolean().default(false),            // imported from a hand-written file: opened on its own screens
});
export type RoadmapListItem = z.infer<typeof roadmapListItem>;
export const roadmapList = z.object({ roadmaps: z.array(roadmapListItem) });
export type RoadmapList = z.infer<typeof roadmapList>;

/** What the server holds for one roadmap, for the "My data" page. `kept` is set on a public or curated roadmap: it cannot be deleted. */
export const storedRoadmap = z.object({
  id: z.string(), title: z.string(), created_at: z.string(), kept: z.enum(["", "public", "curated"]),
  modules: z.number(), concepts: z.number(), ticks: z.number(), jobs: z.number(), study_profile: z.boolean(), resources: z.boolean(),
  is_project: z.boolean().default(false),       // the row only holds a project added on its own
  form: z.boolean().optional(),                 // the subjects chosen on the form are stored with it
  projects: z.array(z.object({ id: z.string(), name: z.string(), kind: z.enum(["repo", "description"]), findings: z.number(), questions: z.number(), reasons: z.number() })).default([]),
});
export type StoredRoadmap = z.infer<typeof storedRoadmap>;
export const myData = z.object({ can_delete: z.boolean(), roadmaps: z.array(storedRoadmap), other_ticks: z.number(), deleted: z.number() });
export type MyData = z.infer<typeof myData>;
export const erased = z.object({ roadmaps: z.number() });
export type Erased = z.infer<typeof erased>;

// ---------------------------------------------------------------- projects (GET/POST /projects...)

export const repoList = z.object({
  repos: z.array(z.object({ name: z.string(), full_name: z.string(), description: z.string(), language: z.string(), fork: z.boolean(), pushed_at: z.string() })),
});
export type RepoChoice = z.infer<typeof repoList>["repos"][number];

export const projectList = z.object({
  max_projects: z.number(),
  projects: z.array(z.object({ id: z.string(), name: z.string(), kind: z.enum(["repo", "description"]), repo_url: z.string().nullable(), questions: z.number(), created_at: z.string() })),
});
export type ProjectList = z.infer<typeof projectList>;

export const projectCreated = z.object({ project_id: z.string(), job_id: z.string() });
export type ProjectCreated = z.infer<typeof projectCreated>;

const link = z.object({ text: z.string(), url: z.string().nullable().default(null) });
export const projectLabel = z.enum(["repo_says", "seen_in_code", "no_reason"]);
export const projectQuestion = z.object({
  id: z.string(), question: z.string(), answer: z.string(), interviewer_checks: z.string(), common_mistake: z.string(),
  label: projectLabel.nullable(), links: z.array(link), my_reason: z.string().nullable(), can_give_reason: z.boolean(),
});
export type ProjectQuestion = z.infer<typeof projectQuestion>;

export const projectView = z.object({
  id: z.string(), name: z.string(), kind: z.enum(["repo", "description"]), repo_url: z.string().nullable(), commit: z.string().nullable(), my_part: z.string(),
  job: z.object({ id: z.string(), status: z.enum(["queued", "running", "needs_key", "done", "failed"]), stage: z.string(), error: z.string().nullable(), nothing_new: z.array(z.string()).default([]) }).nullable(),
  files_read: z.array(z.string()), secrets: z.array(z.object({ file: z.string(), line: z.number() })), dropped_quotes: z.number(),
  findings: z.array(z.object({ id: z.string(), kind: z.enum(["technology", "concept", "decision"]), name: z.string(), quote: z.string(), link, reason_quote: z.string(), reason_link: link.nullable() })),
  chains: z.array(z.object({ id: z.string(), title: z.string(), questions: z.array(projectQuestion), more_allowed: z.boolean() })),
  complete: z.boolean(), more_calls: z.number(), more_github_requests: z.number(),
});
export type ProjectView = z.infer<typeof projectView>;
