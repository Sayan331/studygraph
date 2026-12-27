/**
 * curatedMocks.ts - the data and the mocked API for the curated-roadmap tests (nothing reaches a server, nothing is spent).
 * Why: by default the data is made up here: 16 stages and 520 concepts, larger than the roadmap the screens are built for. With CURATED_DATA set
 * to a folder, the server's own answers saved there are used instead (overview.json and stage-<id>.json); such a folder stays outside the repo.
 * In the made-up data every third concept is marked "Interview first", except in one module per stage, which has none (so it is hidden there).
 * Most tests walk the full roadmap, so `openCurated` starts with "Full roadmap" chosen; a test of the first visit passes `firstVisit`.
 */
import type { Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { signedIn } from "./auth";
import type { CuratedOverview, StageView } from "../../lib/curated";
import type { PathStep } from "../../lib/schemas";

export type Data = { overview: CuratedOverview; stages: Record<string, StageView> };

const time = (video: number, practice: number, articles: number) => ({ video_minutes: video, practice_minutes: practice, articles });
const PRIORITY = ["must", "good", "optional"] as const;
const PRACTICE = {
  type: "exercise" as const, title: "Count the parcels", minutes: 20,
  instructions: "count_parcels(shelves) should add up the parcels on all shelves. It misses one shelf. Find out which, and put it right.\n\ndef count_parcels(shelves):\n    total = 0\n    for i in range(1, len(shelves)):\n        total = total + shelves[i]\n    return total\n\nprint(count_parcels([4, 2, 5]))",
  expected_result: "For [4, 2, 5] the answer is 11.", hint: "Check which number the loop starts at.", url: null,
};
const PROJECT = {
  type: "project" as const, title: "Build it end to end", minutes: 600,
  instructions: "Build a small version with made-up data.\n1. Load the data and split it.\n2. Train a baseline and write down its score.\n3. Change one thing and compare.",
  expected_result: "A table with both scores, and a few sentences on why they differ.", hint: "Keep the test part closed until the end.", url: "https://example.org/project",
};

const uuid = (kind: number, n: number) => `0000000${kind}-0000-4000-8000-${String(n).padStart(12, "0")}`;
const TOPICS = ["Sowing seeds", "Keeping soil", "Watching the weather", "Raised beds", "Old orchards", "Glass houses", "Feeding plants",
  "Cutting back", "Saving seed", "Pond life", "Keeping bees", "Making compost", "Looking after tools", "Garden paths", "Winter work", "Harvest time"];

export function madeUp(total = 520, stageCount = 16): Data {
  const ROADMAP = uuid(3, total);
  const stages: Record<string, StageView> = {};
  const overview: CuratedOverview = { id: ROADMAP, title: `Made-up roadmap (${total} concepts)`, topics: ["testing"], is_sample: false, built: false, stages: [], links: [], progress: { done: 0, total, percent: 0, done_concept_ids: [] },
    sources: [{ title: "A made-up syllabus", url: "https://example.org/syllabus" }, { title: "A made-up guide", url: "https://example.org/guide" }], sources_note: "Made up for testing the screens.",
    author_hours: 800, time: time(4200, 24000, 90), interview_time: time(1500, 3000, 30) };
  let moduleNo = 0, conceptNo = 0;
  let previous: { slug: string; title: string; moduleId: string; moduleTitle: string; stageId: string; stageTitle: string } | null = null;

  for (let s = 0; s < stageCount; s++) {
    const stageId = `stage-${s + 1}`, stageTitle = `Stage ${s + 1}: ${TOPICS[s % TOPICS.length]}`;
    const inStage = Math.floor(total / stageCount) + (s < total % stageCount ? 1 : 0);
    const moduleCount = 4 + (s % 5);                                   // 4 to 8 modules, so the card grid has different shapes
    const view: StageView = { stage_id: stageId, title: stageTitle, steps: [], outside: [], extras: {}, roadmap: { id: ROADMAP, title: overview.title, topics: ["testing"], status: "ready", learner_profile: null, latest_job: null, is_sample: false, modules: [], concepts: [], edges: [], study_order: [], progress: overview.progress } };
    const stage: CuratedOverview["stages"][number] = { id: stageId, title: stageTitle, state: "ready", unwritten: 0, notes_error: "", modules: [], outcome: "You can explain each idea of this stage and build a small version of it yourself.",
      author_hours: 50, project: PROJECT, time: time(270, 1500, 6), interview_time: time(100, 200, 2) };
    for (let m = 0; m < moduleCount; m++) {
      const moduleId = uuid(1, ++moduleNo);
      const moduleTitle = `${TOPICS[(s + m) % TOPICS.length]}, part ${m + 1}`;
      const size = Math.floor(inStage / moduleCount) + (m < inStage % moduleCount ? 1 : 0);
      const ids: string[] = [];
      const marked: string[] = [];
      view.roadmap.modules.push({ id: moduleId, title: moduleTitle, position: moduleNo });
      for (let i = 0; i < size; i++) {
        const n = ++conceptNo, id = uuid(2, n), slug = `c${n}`, title = `Concept ${n}: ${TOPICS[(n + 3) % TOPICS.length]!.toLowerCase()} in practice`;
        ids.push(id);
        const interview = n % 3 === 1 && m !== 1;                      // the second module of a stage has none
        if (interview) marked.push(id);
        view.extras[slug] = { priority: PRIORITY[n % 3 === 1 ? 0 : n % 3 === 2 ? 1 : 2]!, interview_first: interview, practice: n % 4 === 0 ? [] : [PRACTICE] };
        view.roadmap.concepts.push({ id, slug, title, module_id: moduleId, level: (["foundation", "core", "advanced"] as const)[n % 3]!, description: `What concept ${n} is, in two made-up sentences. It comes before the video.`, why_it_matters: "It stands for a real one, so that the screens can be checked at full size.",
          relates_to_summary: "It builds on the concept before it.", key_terms: ["baseline", "made-up term"], est_minutes: null, market_weight: 0.5, interview_questions: [{ question: `What is concept ${n}?`, follow_ups: ["Why?"], strong_answer_includes: ["a made-up answer"] }] });
        view.roadmap.study_order.push(slug);
        if (previous) {
          const link = { source: previous.slug, target: slug, kind: "prerequisite" };
          const before = stages[previous.stageId]?.extras[previous.slug] ?? view.extras[previous.slug]!;
          if (previous.stageId === stageId) view.roadmap.edges.push(link);
          else {
            view.outside.push({ concept_slug: slug, direction: "needs", slug: previous.slug, title: previous.title, module_id: previous.moduleId, module_title: previous.moduleTitle, stage_id: previous.stageId, stage_title: previous.stageTitle, interview_first: before.interview_first });
            stages[previous.stageId]!.outside.push({ concept_slug: previous.slug, direction: "unlocks", slug, title, module_id: moduleId, module_title: moduleTitle, stage_id: stageId, stage_title: stageTitle, interview_first: interview });
          }
          if (previous.moduleId !== moduleId) overview.links.push({ source: previous.moduleId, target: moduleId });
        }
        previous = { slug, title, moduleId, moduleTitle, stageId, stageTitle };
        view.steps.push(madeUpStep(n, id, slug, title, moduleId));
      }
      stage.modules.push({ id: moduleId, title: moduleTitle, position: moduleNo, concept_ids: ids, interview_ids: marked });
    }
    overview.links.push({ source: stage.modules[0]!.id, target: stage.modules[2]!.id });   // a link between cards that are not neighbours
    overview.stages.push(stage);
    stages[stageId] = view;
  }
  return { overview, stages };
}

/** Most concepts have a video; some only an article, a note, or nothing, so every shape is on screen. */
function madeUpStep(n: number, id: string, slug: string, title: string, moduleId: string): PathStep {
  const kind = n % 9 === 4 ? "article" : n % 17 === 5 ? "note" : n % 23 === 7 ? "nothing" : "video";
  const video = `vid${String(n).padStart(8, "0")}`;
  const article = { kind: "article" as const, title: "A made-up article", url: "https://example.org/a", domain: "example.org", section: "Part two", summary: "What it teaches, in our own words." };
  const note = { kind: "note" as const, title: "Written for this roadmap", url: "", domain: "", section: "", summary: "Remember the made-up rule of this concept." };
  return {
    position: n, concept_id: id, concept_slug: slug, concept_title: title, module_id: moduleId, level: (["foundation", "core", "advanced"] as const)[n % 3]!, est_minutes: null, gap: kind !== "video", built: true, done: false,
    why_next: n % 4 === 0 ? "It builds on the concept before it." : "", watch_minutes: kind === "video" ? 9 : 0, time_note: kind === "video" ? "Video running time." : "", study_minutes: kind === "video" ? 9 : 0, time_is_estimate: false, time_label: kind === "video" ? "9 min of video" : "",
    segments: kind === "video" ? [{ youtube_id: video, start_s: 60, end_s: 600, role: "primary", ref: `${video}:60-600`, summary: "A made-up stretch.", whole: false }] : [],
    fallback: kind === "article" ? [article] : kind === "note" ? [note] : kind === "video" && n % 5 === 0 ? [article, note] : [],
    videos: kind === "video" ? { [video]: { youtube_id: video, title: "A made-up video", channel_title: "Made-up channel", duration_s: 900 } } : {},
  };
}

export function load(): Data {
  const folder = process.env.CURATED_DATA;
  if (!folder) return madeUp();
  const read = (name: string) => JSON.parse(fs.readFileSync(path.join(folder, name), "utf-8"));
  const overview = read("overview.json") as CuratedOverview;
  return { overview, stages: Object.fromEntries(overview.stages.map((s) => [s.id, read(`stage-${s.id}.json`) as StageView])) };
}

/** The whole API of a curated roadmap, mocked. Returns the paths asked for, to show that only the opened stage is loaded. */
export async function openCurated(page: Page, data: Data, viewport: { width: number; height: number }, query = "", { firstVisit = false } = {}): Promise<string[]> {
  const asked: string[] = [];
  if (!firstVisit) await page.addInitScript(() => {             // once per tab, so a choice made in the test is remembered
    if (!sessionStorage.getItem("__list")) { sessionStorage.setItem("__list", "1"); localStorage.setItem("studygraph.curatedList", "full"); }
  });
  const ticked = new Set(data.overview.progress.done_concept_ids);
  const id = data.overview.id;
  await signedIn(page);
  await page.route((url) => url.port === "8000", (route) => {
    const p = new URL(route.request().url()).pathname;
    asked.push(p);
    if (p === "/me") return route.fulfill({ json: { email: "ada@example.com", email_verified: true, invited: true } });
    const total = data.overview.progress.total;
    const summary = () => ({ done: ticked.size, total, percent: Math.floor((ticked.size * 100) / total), done_concept_ids: [...ticked] });
    if (p === `/roadmaps/${id}/stages`) return route.fulfill({ json: { ...data.overview, progress: summary() } });
    const stage = p.startsWith(`/roadmaps/${id}/stages/`) ? data.stages[decodeURIComponent(p.split("/").pop()!)] : undefined;
    if (stage) return route.fulfill({ json: stage });
    if (route.request().method() === "PUT" && p.startsWith(`/roadmaps/${id}/progress/`)) {
      const concept = p.split("/").pop()!, done = (route.request().postDataJSON() as { done: boolean }).done;
      if (done) ticked.add(concept); else ticked.delete(concept);
      return route.fulfill({ json: { concept_id: concept, done, updated_at: "2026-12-26T00:00:00Z", progress: summary() } });
    }
    return route.abort();
  });
  await page.setViewportSize(viewport);
  await page.goto(`/c/${id}${query}`);
  await page.getByRole("navigation", { name: "Where you are" }).waitFor({ timeout: 30000 });
  await page.waitForTimeout(600);
  return asked;
}
