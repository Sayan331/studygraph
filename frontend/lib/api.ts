/**
 * api.ts - the single fetch wrapper for the backend.
 * Why: every request goes through here so that (1) the BYOK headers are attached in one place, (2) every reply is validated with zod,
 * (3) errors become one ApiError with the backend's own "detail" text, which is safe to show (the backend never echoes keys),
 * (4) the signed-in learner's login token is sent as `Authorization: Bearer ...`, and a 401 answer ("not signed in or the login is no longer
 * valid") is reported to the auth store, which signs this device out and opens the sign-in page.
 */
import type { ZodType } from "zod";
import { curatedOverview, stageView, type CuratedOverview, type StageView } from "./curated";
import { API_URL } from "./config";
import { accessToken } from "./supabase";
import { packPrompt, packResult, packView, type PackPrompt, type PackResult, type PackView } from "./pack";
import { foundSubjects, matchedSubject, planAnswer, subjectBuilt, toPlanForm, type FoundSubjects, type MatchedSubject, type SubjectBuilt, type SubjectForm, type SubjectPlan } from "./subjects";
import { erased, jobStatus, projectCreated, projectList, projectQuestion, projectView, repoList, type ProjectCreated, type ProjectList, type ProjectQuestion, type ProjectView, type RepoChoice, keyTestResult, me, modelsView, myData, pathView, prepareEstimate, profilerQuestions, progressSaved, roadmapCreated, roadmapList, roadmapView, type Erased, type Intake, type JobStatus, type KeyTestResult, type Me, type ModelsView, type MyData, type PathView, type PrepareEstimate, type ProgressSaved, type RoadmapList, type RoadmapView, type RoadmapCreated } from "./schemas";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

type Options = { method?: "GET" | "POST" | "PUT" | "DELETE"; body?: unknown; text?: string; headers?: Record<string, string> };      // `text`: sent as it is

let unauthorizedHandler: (() => void) | null = null;
/** The auth store registers what to do on a 401 (kept here so api.ts does not import the store, which imports api.ts). */
export const onUnauthorized = (handler: () => void): void => { unauthorizedHandler = handler; };

export async function request<T>(path: string, schema: ZodType<T>, options: Options = {}): Promise<T> {
  const token = await accessToken();
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      method: options.method ?? "GET",
      headers: { ...(options.body ? { "Content-Type": "application/json" } : options.text !== undefined ? { "Content-Type": "text/plain; charset=utf-8" } : {}), ...(token ? { Authorization: `Bearer ${token}` } : {}), ...options.headers },
      body: options.body ? JSON.stringify(options.body) : options.text,
    });
  } catch {
    throw new ApiError(0, "Cannot reach the StudyGraph server. Is it running? (The free server may need about a minute to wake up.)");
  }
  if (response.status === 401) unauthorizedHandler?.();
  if (!response.ok) throw new ApiError(response.status, await errorText(response));
  return schema.parse(await response.json());
}

async function errorText(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) return "Some fields are missing or invalid.";
  } catch {
    /* not JSON: fall through */
  }
  return `The server answered with an error (${response.status}).`;
}

/** Am I on the invite list? (Reading the sample and my own roadmaps never needs it; starting work does.) */
export const getMe = (): Promise<Me> => request("/me", me);

export const getModels = (): Promise<ModelsView> => request("/models", modelsView);

export const testKey = (headers: Record<string, string>): Promise<KeyTestResult> => request("/keys/test", keyTestResult, { method: "POST", headers });

/** Step 1 of the intake: the profiler's follow-up questions (stores nothing on the server). */
export const getProfileQuestions = (intake: Intake, headers: Record<string, string>): Promise<string[]> =>
  request("/roadmaps/profile", profilerQuestions, { method: "POST", body: intake, headers }).then((r) => r.questions);

/** Step 2: create the roadmap and start the planning job; `intake.answers` carries the answers to step 1's questions. */
export const createRoadmap = (intake: Intake, headers: Record<string, string>): Promise<RoadmapCreated> =>
  request("/roadmaps", roadmapCreated, { method: "POST", body: intake, headers });

export const getJob = (jobId: string): Promise<JobStatus> => request(`/jobs/${jobId}`, jobStatus);

export const retryJob = (jobId: string, headers: Record<string, string>): Promise<RoadmapCreated> =>
  request(`/jobs/${jobId}/retry`, roadmapCreated, { method: "POST", headers });

export const getRoadmap = (id: string): Promise<RoadmapView> => request(`/roadmaps/${id}`, roadmapView);

export const getPath = (id: string): Promise<PathView> => request(`/roadmaps/${id}/path`, pathView);

/** What a signed-out visitor would get for a curated roadmap: its overview, or null when it is not public (or the server does not answer).
 * Deliberately without the login token and outside `request`: the home page must offer only what every visitor can open, and a private
 * roadmap's 401 must not send anybody to the sign-in page. */
export async function getPublicRoadmap(id: string): Promise<CuratedOverview | null> {
  try {
    const response = await fetch(`${API_URL}/roadmaps/${id}/stages`, { signal: AbortSignal.timeout(6000) });
    if (!response.ok) return null;
    const overview = curatedOverview.safeParse(await response.json());
    return overview.success && overview.data.is_sample ? overview.data : null;
  } catch {
    return null;
  }
}

/** A curated roadmap's stages and modules; then one stage at a time. */
export const getStages = (id: string): Promise<CuratedOverview> => request(`/roadmaps/${id}/stages`, curatedOverview);
export const getStage = (id: string, stageId: string): Promise<StageView> => request(`/roadmaps/${id}/stages/${encodeURIComponent(stageId)}`, stageView);

/** Look for a video again for one concept (409 from the server if it already has one). */
export const regenerateNode = (conceptId: string, headers: Record<string, string>): Promise<RoadmapCreated> =>
  request(`/nodes/${conceptId}/regenerate`, roadmapCreated, { method: "POST", headers });

/** What "Prepare this module" can cost at most (Supadata credits) and what is left; starts nothing. */
export const getPrepareEstimate = (roadmapId: string, moduleId: string): Promise<PrepareEstimate> =>
  request(`/roadmaps/${roadmapId}/prepare_estimate?module_id=${encodeURIComponent(moduleId)}`, prepareEstimate);

/** Start the one-module job: find videos, fill gaps, build the path. */
export const prepareModule = (roadmapId: string, moduleId: string, headers: Record<string, string>): Promise<RoadmapCreated> =>
  request(`/roadmaps/${roadmapId}/prepare`, roadmapCreated, { method: "POST", body: { module_id: moduleId }, headers });

/** The current learner's roadmaps for the "My roadmaps" page. */
export const listRoadmaps = (): Promise<RoadmapList> => request("/roadmaps", roadmapList);

/** Tick or untick one concept; the answer has the roadmap's new totals. */
export const setProgress = (roadmapId: string, conceptId: string, done: boolean): Promise<ProgressSaved> =>
  request(`/roadmaps/${roadmapId}/progress/${conceptId}`, progressSaved, { method: "PUT", body: { done } });

/** What the server stores for the signed-in learner, and the two ways to delete it. */
export const getMyData = (): Promise<MyData> => request("/me/data", myData);
export const deleteRoadmapContent = (id: string): Promise<Erased> => request(`/roadmaps/${id}/content`, erased, { method: "DELETE" });
export const deleteEverything = (): Promise<Erased> => request("/me/data", erased, { method: "DELETE" });

/** Projects: the learner's own repositories or descriptions, and the interview questions about them. */
export type NewProject = { kind: "repo"; repo: string; my_part: string } | { kind: "description"; name: string; answers: Record<string, string> };
export const listProjects = (): Promise<ProjectList> => request("/projects", projectList);
export const listRepos = (username: string): Promise<RepoChoice[]> => request(`/projects/repos?username=${encodeURIComponent(username)}`, repoList).then((r) => r.repos);
export const createProject = (body: NewProject, headers: Record<string, string>): Promise<ProjectCreated> => request("/projects", projectCreated, { method: "POST", body, headers });
export const getProject = (id: string): Promise<ProjectView> => request(`/projects/${id}`, projectView);
export const continueProject = (id: string, headers: Record<string, string>): Promise<ProjectCreated> => request(`/projects/${id}/continue`, projectCreated, { method: "POST", headers });
export const moreQuestions = (id: string, chain: string, headers: Record<string, string>): Promise<ProjectCreated> =>
  request(`/projects/${id}/questions`, projectCreated, { method: "POST", body: { chain }, headers });
export const giveReason = (id: string, questionId: string, reason: string, headers: Record<string, string>): Promise<ProjectQuestion> =>
  request(`/projects/${id}/questions/${questionId}/reason`, projectQuestion, { method: "POST", body: { reason }, headers });

/** The subject form. "Find" stores nothing; "build" makes the roadmap of one subject (copied if it is prepared, planned otherwise). */
export const findSubjects = (form: SubjectForm, headers: Record<string, string>): Promise<FoundSubjects> =>
  request("/subjects/find", foundSubjects, { method: "POST", body: { form: toPlanForm(form) }, headers });
export const matchSubject = (name: string, existing: string[]): Promise<MatchedSubject> => request("/subjects/match", matchedSubject, { method: "POST", body: { name, existing } });
export type BuildBody = { scope: "complete" | "some"; writer?: "chat"; subjects: { name: string; reason_from: string; quote: string; project: string; usual_for: string; level: string | null; ticked: boolean; use_core: string | null }[] };
export const buildSubjects = (form: SubjectForm, body: BuildBody, headers: Record<string, string>): Promise<SubjectBuilt> =>
  request("/subjects/build", subjectBuilt, { method: "POST", body: { form: toPlanForm(form), ...body }, headers });
export const getSubjectPlan = (roadmapId: string): Promise<SubjectPlan | null> => request(`/subjects/plans/${roadmapId}`, planAnswer).then((r) => r.plan);
/** "Continue" and "Try again": plan what is left of a roadmap built subject by subject. `light`: go on without the stronger model. */
export const continueBuild = (roadmapId: string, headers: Record<string, string>, light = false): Promise<{ job_id: string }> =>
  request(`/subjects/plans/${roadmapId}/continue`, subjectBuilt, { method: "POST", body: { light }, headers }).then((r) => ({ job_id: r.job_id ?? "" }));
export const stopBuild = (roadmapId: string): Promise<SubjectBuilt> => request(`/subjects/plans/${roadmapId}/stop`, subjectBuilt, { method: "POST" });
/** The notes of one stage; `job_id` null = there is nothing to write. */
/** The prompt pack of a roadmap whose notes your own chat writes: its parts, one part's prompt, and sending an answer back. */
export const getPack = (roadmapId: string): Promise<PackView> => request(`/subjects/plans/${roadmapId}/pack`, packView);
export const getPackPrompt = (roadmapId: string, stageId: string, part: number): Promise<PackPrompt> =>
  request(`/subjects/plans/${roadmapId}/pack/${encodeURIComponent(stageId)}/${part}`, packPrompt);
export const sendPack = (roadmapId: string, stageId: string, part: number, answer: string): Promise<PackResult> =>
  request(`/subjects/plans/${roadmapId}/pack/${encodeURIComponent(stageId)}/${part}`, packResult, { method: "POST", text: answer });
export const writeStageNotes = (roadmapId: string, stageId: string, headers: Record<string, string>): Promise<SubjectBuilt> =>
  request(`/subjects/plans/${roadmapId}/stages/${encodeURIComponent(stageId)}/notes`, subjectBuilt, { method: "POST", headers });
