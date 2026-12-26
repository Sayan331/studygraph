/**
 * curatedMocks.ts - the data and the mocked API for the curated-roadmap tests (nothing reaches a server, nothing is spent).
 * Why: by default the data is made up here: 16 stages and 520 concepts, larger than the roadmap the screens are built for. With CURATED_DATA set
 * to a folder, the server's own answers saved there are used instead (overview.json and stage-<id>.json); such a folder stays outside the repo.
 */
import type { Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { signedIn } from "./auth";
import type { CuratedOverview, StageView } from "../../lib/curated";
import type { PathStep } from "../../lib/schemas";

export type Data = { overview: CuratedOverview; stages: Record<string, StageView> };

const uuid = (kind: number, n: number) => `0000000${kind}-0000-4000-8000-${String(n).padStart(12, "0")}`;
const TOPICS = ["Sowing seeds", "Keeping soil", "Watching the weather", "Raised beds", "Old orchards", "Glass houses", "Feeding plants",
  "Cutting back", "Saving seed", "Pond life", "Keeping bees", "Making compost", "Looking after tools", "Garden paths", "Winter work", "Harvest time"];

export function madeUp(total = 520, stageCount = 16): Data {
  const ROADMAP = uuid(3, total);
  const stages: Record<string, StageView> = {};
  const overview: CuratedOverview = { id: ROADMAP, title: `Made-up roadmap (${total} concepts)`, topics: ["testing"], is_sample: false, stages: [], links: [], progress: { done: 0, total, percent: 0, done_concept_ids: [] } };
  let moduleNo = 0, conceptNo = 0;
  let previous: { slug: string; title: string; moduleId: string; moduleTitle: string; stageId: string; stageTitle: string } | null = null;

  for (let s = 0; s < stageCount; s++) {
    const stageId = `stage-${s + 1}`, stageTitle = `Stage ${s + 1}: ${TOPICS[s % TOPICS.length]}`;
    const inStage = Math.floor(total / stageCount) + (s < total % stageCount ? 1 : 0);
    const moduleCount = 4 + (s % 5);                                   // 4 to 8 modules, so the card grid has different shapes
    const view: StageView = { stage_id: stageId, title: stageTitle, steps: [], outside: [], roadmap: { id: ROADMAP, title: overview.title, topics: ["testing"], status: "ready", learner_profile: null, latest_job: null, is_sample: false, modules: [], concepts: [], edges: [], study_order: [], progress: overview.progress } };
    const stage: CuratedOverview["stages"][number] = { id: stageId, title: stageTitle, modules: [] };
    for (let m = 0; m < moduleCount; m++) {
      const moduleId = uuid(1, ++moduleNo);
      const moduleTitle = `${TOPICS[(s + m) % TOPICS.length]}, part ${m + 1}`;
      const size = Math.floor(inStage / moduleCount) + (m < inStage % moduleCount ? 1 : 0);
      const ids: string[] = [];
      view.roadmap.modules.push({ id: moduleId, title: moduleTitle, position: moduleNo });
      for (let i = 0; i < size; i++) {
        const n = ++conceptNo, id = uuid(2, n), slug = `c${n}`, title = `Concept ${n}: ${TOPICS[(n + 3) % TOPICS.length]!.toLowerCase()} in practice`;
        ids.push(id);
        view.roadmap.concepts.push({ id, slug, title, module_id: moduleId, level: (["foundation", "core", "advanced"] as const)[n % 3]!, description: "A made-up concept.", why_it_matters: "It stands for a real one, so that the screens can be checked at full size.",
          relates_to_summary: "Made up.", key_terms: [], est_minutes: null, market_weight: 0.5, interview_questions: [{ question: `What is concept ${n}?`, follow_ups: ["Why?"], strong_answer_includes: ["a made-up answer"] }] });
        view.roadmap.study_order.push(slug);
        if (previous) {
          const link = { source: previous.slug, target: slug, kind: "prerequisite" };
          if (previous.stageId === stageId) view.roadmap.edges.push(link);
          else {
            view.outside.push({ concept_slug: slug, direction: "needs", slug: previous.slug, title: previous.title, module_id: previous.moduleId, module_title: previous.moduleTitle, stage_id: previous.stageId, stage_title: previous.stageTitle });
            stages[previous.stageId]!.outside.push({ concept_slug: previous.slug, direction: "unlocks", slug, title, module_id: moduleId, module_title: moduleTitle, stage_id: stageId, stage_title: stageTitle });
          }
          if (previous.moduleId !== moduleId) overview.links.push({ source: previous.moduleId, target: moduleId });
        }
        previous = { slug, title, moduleId, moduleTitle, stageId, stageTitle };
        view.steps.push(madeUpStep(n, id, slug, title, moduleId));
      }
      stage.modules.push({ id: moduleId, title: moduleTitle, position: moduleNo, concept_ids: ids });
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
export async function openCurated(page: Page, data: Data, viewport: { width: number; height: number }, query = ""): Promise<string[]> {
  const asked: string[] = [];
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
