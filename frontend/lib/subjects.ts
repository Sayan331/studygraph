/**
 * subjects.ts - the subject form of "New roadmap": what the server answers, and every word the screens say about it (pure, unit-tested).
 * Why: the screens must not invent anything. A reason is the learner's own words with where they were found, or "Usual for" the job they named
 * (never shown as a quote); the number of model calls comes from the server; these functions only turn that into sentences.
 */
import { z } from "zod";
import type { Goal } from "./schemas";

export const level = z.enum(["none", "beginner", "intermediate", "advanced"]);
export type Level = z.infer<typeof level>;

export const reasonFrom = z.enum(["asked", "added", "in_words", "role", "background", "job_description", "project", "usual"]);
export type ReasonFrom = z.infer<typeof reasonFrom>;
export const coreOption = z.object({ subject: z.string(), title: z.string(), version: z.number(), published_on: z.string(), covers: z.string(), not_covered: z.string() });
export type CoreOption = z.infer<typeof coreOption>;
export const suggestion = z.object({
  name: z.string(), reason_from: reasonFrom, quote: z.string().default(""), project: z.string().default(""), usual_for: z.string().default(""),
  level: level.nullable().default(null),
  core: z.object({ kind: z.enum(["matched", "unsure", "none"]), options: z.array(coreOption) }),
});
export type Suggestion = z.infer<typeof suggestion>;
const count = z.object({ light: z.number(), strong: z.number() });
export const foundSubjects = z.object({
  subjects: z.array(suggestion), calls: z.object({ planned: count, prepared: count }), personal: z.boolean(),
  left_out: z.object({ no_reason: z.number(), over_limit: z.number(), instructions: z.number() }), contacts_removed: z.boolean(), model_calls: z.number(), nothing_found: z.boolean().default(false),
});
export type FoundSubjects = z.infer<typeof foundSubjects>;
export const matchedSubject = z.object({ duplicate_of: z.string().nullable(), subject: suggestion.nullable() });
export type MatchedSubject = z.infer<typeof matchedSubject>;
export const subjectBuilt = z.object({ roadmap_id: z.string(), job_id: z.string().nullable(), stages: z.number() });
export type SubjectBuilt = z.infer<typeof subjectBuilt>;

export const topicNote = z.object({ kind: z.enum(["raised", "extra", "known"]), reason_from: z.string(), quote: z.string(), project: z.string().default("") });
export type TopicNote = z.infer<typeof topicNote>;
export const stageState = z.enum(["waiting", "planning", "ready", "paused", "failed"]);
export type StageState = z.infer<typeof stageState>;
const personalState = z.object({ state: z.enum(["none", "pending", "done", "failed"]), raised: z.number(), added: z.number(), job_id: z.string().nullable(), error: z.string().nullable() });
export const planSubject = z.object({
  name: z.string(), reason_from: reasonFrom, quote: z.string(), project: z.string(), usual_for: z.string().default(""), level: level.nullable(),
  state: z.enum([...stageState.options, "not_chosen"]),
  stage: z.string(), title: z.string(), error: z.string(), basic: z.boolean(),           // `stage` is "" for a subject that was not chosen
  prepared: z.object({ subject: z.string(), title: z.string(), version: z.number(), published_on: z.string() }).nullable(),
  personal: personalState, topics: z.number(), written: z.number(),
  shared: z.array(z.object({ title: z.string(), with_title: z.string(), stage: z.string() })),
});
export type PlanSubject = z.infer<typeof planSubject>;
export const subjectPlan = z.object({
  scope: z.enum(["complete", "some"]), writer: z.enum(["studygraph", "chat"]).default("studygraph"), subjects: z.array(planSubject), personal: personalState,
  module_id: z.string().nullable(), notes: z.record(z.string(), z.array(topicNote)), prepared_concepts: z.array(z.string()),
  job: z.object({ id: z.string(), status: z.string() }).nullable(), writing: z.record(z.string(), z.string()),       // stage -> its notes job
  can_continue: z.boolean(), pause: z.string(), hours_planned: z.number(), hours_available: z.number().nullable(),
});
export type SubjectPlan = z.infer<typeof subjectPlan>;
export const planAnswer = z.object({ plan: subjectPlan.nullable() });

/** What is typed on the first screen. Texts stay as typed; the server cleans them. */
export type SubjectForm = {
  goal: Goal; inWords: string; targetRole: string; background: string; wanted: string; known: string; jobDescription: string; projectIds: string[];
  weeklyHours: string; date: string;
};
export const EMPTY_SUBJECT_FORM: SubjectForm = { goal: "placement", inWords: "", targetRole: "", background: "", wanted: "", known: "", jobDescription: "", projectIds: [], weeklyHours: "10", date: "" };

export const MAX_WANTED = 12, MAX_KNOWN = 30;
export const splitList = (text: string): string[] => text.split(/[,\n]/).map((t) => t.trim()).filter(Boolean);

export type SubjectFormErrors = { nothing?: string; wanted?: string; known?: string; weeklyHours?: string; date?: string };

/** `today` as YYYY-MM-DD. The server checks again; this only tells the learner sooner. */
export function subjectFormErrors(f: SubjectForm, today: string): SubjectFormErrors {
  const errors: SubjectFormErrors = {};
  const says = [f.inWords, f.targetRole, f.background, f.jobDescription].some((t) => t.trim()) || splitList(f.wanted).length > 0 || f.projectIds.length > 0;
  if (!says) errors.nothing = "Tell us something first: your goal in your own words, a role, a job description, or a subject you want.";
  if (splitList(f.wanted).length > MAX_WANTED) errors.wanted = `At most ${MAX_WANTED} subjects.`;
  if (splitList(f.known).length > MAX_KNOWN) errors.known = `At most ${MAX_KNOWN} topics.`;
  const hours = Number(f.weeklyHours);
  if (!Number.isInteger(hours) || hours < 1 || hours > 80) errors.weeklyHours = "A whole number from 1 to 80.";
  if (f.date && f.date <= today) errors.date = "Pick a later date, or leave it empty.";
  return errors;
}

export const toPlanForm = (f: SubjectForm) => ({
  goal: f.goal, in_words: f.inWords.trim(), target_role: f.targetRole.trim(), background: f.background.trim(), wanted: splitList(f.wanted),
  known_topics: splitList(f.known), job_description: f.jobDescription.trim(), project_ids: f.projectIds, weekly_hours: Number(f.weeklyHours), deadline: f.date || null,
});

/** One row of the second screen. `useCore`: the learner's "use the prepared one" for a name that only might match. */
export type Row = Suggestion & { ticked: boolean; useCore: string | null };
export const toRow = (s: Suggestion): Row => ({ ...s, ticked: false, useCore: null });

/** What is said when the texts gave no subject of their own. `any`: the learner had named some, which are listed. */
export const nothingFoundLine = (any: boolean): string =>
  `We found no ${any ? "other " : ""}subject in what you wrote. Add the subjects you want yourself below, or go back and name the job you are preparing for.`;
export type Scope = "complete" | "some";
/** Who writes a planned subject's notes: StudyGraph with the learner's key, or their own ChatGPT or Claude chat. */
export type Writer = "studygraph" | "chat";

export function reasonLine(s: { reason_from: ReasonFrom; quote: string; project: string; usual_for: string }): string {
  if (s.reason_from === "usual") return `Usual for: ${s.usual_for}`;
  if (s.reason_from === "asked") return "You asked for it";
  if (s.reason_from === "added") return "You added it";
  const from = { in_words: "In your words", role: "From the role", background: "From your background", job_description: "From the job description",
    project: s.project ? `From your project ${s.project}` : "From your project" }[s.reason_from];
  return `${from}: “${s.quote}”`;
}

/** The subjects the roadmap is for: all of them, or the ticked ones. */
export const chosenRows = (rows: Row[], scope: Scope | null): Row[] => (scope === "complete" ? rows : scope === "some" ? rows.filter((r) => r.ticked) : []);

/** The prepared subject this row would be copied from, or null when it is planned. */
export function preparedFor(row: Row): CoreOption | null {
  if (row.core.kind === "matched") return row.core.options[0] ?? null;
  return row.core.options.find((o) => o.subject === row.useCore) ?? null;
}

const calls = (n: number) => `${n} model call${n === 1 ? "" : "s"}`;

/** "About 10 model calls, 1 on the slower model": the numbers are the server's estimates. */
export function callsLine(row: Row, found: Pick<FoundSubjects, "calls" | "personal">): string {
  if (preparedFor(row)) {
    const n = found.calls.prepared.light + found.calls.prepared.strong;
    return found.personal && n > 0 ? `Prepared, so it is ready at once. Then about ${calls(n)} to fit it to your job and projects.` : "Prepared, so it is ready at once: no model calls.";
  }
  const { light, strong } = found.calls.planned;
  return `About ${calls(light + strong)}${strong > 0 ? `, ${strong} on the slower model` : ""}.`;
}

/** True if this stage of the plan is one the learner's own chat writes (a planned subject of a "chat" roadmap). */
export const fromChat = (plan: Pick<SubjectPlan, "writer" | "subjects"> | null, stageId: string): boolean =>
  plan?.writer === "chat" && !!plan.subjects.find((s) => s.stage === stageId && !s.prepared);

/** What building the chosen subjects takes, added up. Planning all of them happens in one go; notes are written later, a stage at a time. */
export function totalLine(chosen: Row[], found: Pick<FoundSubjects, "calls" | "personal">): string {
  if (chosen.length === 0) return "";
  if (chosen.length === 1) return `1 subject. ${callsLine(chosen[0]!, found)}`;
  const planned = chosen.filter((r) => !preparedFor(r)).length, prepared = chosen.length - planned;
  const perPrepared = found.personal ? found.calls.prepared : { light: 0, strong: 0 };
  const light = planned * found.calls.planned.light + prepared * perPrepared.light;
  const strong = planned * found.calls.planned.strong + prepared * perPrepared.strong;
  const start = `${chosen.length} subjects, each a stage of one roadmap.`;
  const ready = prepared > 0 ? ` ${prepared} prepared and ready at once.` : "";
  if (light + strong === 0) return `${start}${ready} No model calls.`;
  return `${start}${ready} About ${calls(light + strong)}${strong > 0 ? `, ${strong} on the slower model` : ""}, one subject after another.`;
}

export const day = (iso: string): string => new Date(`${iso.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

export function leftOutLines(found: FoundSubjects): string[] {
  const out: string[] = [];
  const { over_limit, instructions } = found.left_out;          // a suggestion without a reason is dropped without a word
  if (over_limit > 0) out.push(`${over_limit} more subject${over_limit === 1 ? " was" : "s were"} found than the list holds.`);
  if (instructions > 0) out.push("Some lines read like instructions to an AI. They were removed and nothing was done with them.");
  if (found.contacts_removed) out.push("Contact details and links were removed before anything was sent.");
  return out;
}

export function personalLine(p: SubjectPlan["personal"]): string {
  if (p.state === "pending") return "Adding the part for your job and projects…";
  if (p.state === "failed") return "Personal part not added yet.";
  if (p.state !== "done") return "";
  if (p.raised === 0 && p.added === 0) return "Nothing needed changing for your job and projects.";
  const parts = [p.raised > 0 && `${p.raised} topic${p.raised === 1 ? "" : "s"} moved earlier`, p.added > 0 && `${p.added} topic${p.added === 1 ? "" : "s"} added`];
  return `For your job and projects: ${parts.filter(Boolean).join(", ")}.`;
}

export function noteLine(n: TopicNote): string {
  if (n.kind === "known") return "You said you know this";
  return `${n.kind === "raised" ? "Raised for you" : "Added for you"}: “${n.quote}”`;
}

// ---------------------------------------------------------------- a roadmap of several subjects, while and after it is built

/** The subjects that are stages of the roadmap (the others were not chosen). */
export const stagesOf = (plan: Pick<SubjectPlan, "subjects">): PlanSubject[] => plan.subjects.filter((s) => s.state !== "not_chosen");

export const isBuilding = (plan: Pick<SubjectPlan, "job">): boolean => plan.job?.status === "queued" || plan.job?.status === "running";

export const STATE_WORDS: Record<StageState, string> = {
  waiting: "Waiting to be planned", planning: "Being planned now", ready: "Ready", paused: "Paused", failed: "Not planned",
};

const PAUSE_LINES: Record<string, string> = {
  daily: "You have reached today's limit of planned subjects. Press Continue tomorrow.",
  strong: "The stronger model's daily limit is used up. Press Continue tomorrow, or go on now with the light model: those stages are marked basic.",
  quota: "Your model key's daily limit is used up. Press Continue tomorrow.",
  provider: "The model's service kept failing. Press Continue in a while.",
  auth: "Your model key was rejected. Check it in Settings, then press Continue.",
  stopped: "Stopped. What is ready stays; press Continue to go on.",
};

/** One sentence about where the build is; "" when everything is planned and fitted. */
export function buildLine(plan: Pick<SubjectPlan, "subjects" | "job" | "pause" | "personal">): string {
  const stages = stagesOf(plan), ready = stages.filter((s) => s.state === "ready").length;
  if (isBuilding(plan)) {
    const now = stages.find((s) => s.state === "planning");
    if (ready === stages.length) return "Adding the part for your job and projects…";
    return `${ready} of ${stages.length} subjects ready.${now ? ` Planning ${now.title} now.` : ""} You can close this page and come back.`;
  }
  if (ready === stages.length) return "";
  const left = `${ready} of ${stages.length} subjects ready.`;
  if (plan.pause) return `${left} ${PAUSE_LINES[plan.pause] ?? "Paused. Press Continue to go on."}`;
  if (stages.some((s) => s.state === "failed")) return `${left} Some subjects could not be planned; the others are not affected.`;
  return `${left} Press Continue to plan the rest.`;
}

/** With a date: what is planned against what the learner has. "" without a date or before anything is planned. */
export function hoursLine(plan: Pick<SubjectPlan, "hours_planned" | "hours_available">): string {
  const { hours_planned: planned, hours_available: has } = plan;
  if (has === null || planned === 0) return "";
  const line = `Planned: about ${planned} h. You have about ${has} h until your date.`;
  return planned > has ? `${line} Start with the must-know topics.` : line;
}
