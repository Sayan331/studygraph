/**
 * curated.ts - the shapes and pure rules of a curated roadmap's screens: stages -> modules -> concepts (no React, unit-tested).
 * Why: a curated roadmap holds hundreds of concepts, too many for one graph or one list. The server sends an overview (stages and modules) and
 * then one stage at a time; these functions turn that into the cards of each level and into the small roadmap the graph and the path already
 * know how to draw. Ticks live in one place, the overview's `progress`, so every level counts the same ones.
 * "Interview first" is a filter over the same data: the functions take `only`, the ids in that list (null = the full roadmap). Numbers of stages
 * and modules stay those of the full roadmap, and nothing is reordered.
 */
import { z } from "zod";
import { percentOf } from "./progress";
import { STATE_WORDS, stageState } from "./subjects";
import { pathStep, progressSummary, roadmapView, type PathStep, type ProgressSummary, type RoadmapView } from "./schemas";

export const studyTime = z.object({ video_minutes: z.number(), practice_minutes: z.number(), articles: z.number() });
export type StudyTime = z.infer<typeof studyTime>;

export const practiceItem = z.object({
  type: z.enum(["quick_check", "exercise", "task", "project"]), title: z.string(), instructions: z.string(), minutes: z.number(),
  url: z.string().nullable().optional(), expected_result: z.string().nullable().optional(), hint: z.string().nullable().optional(),
});
export type PracticeItem = z.infer<typeof practiceItem>;

export const curatedOverview = z.object({
  id: z.string(), title: z.string(), topics: z.array(z.string()), is_sample: z.boolean().default(false),
  built: z.boolean().default(false),                    // built from the subject form: its stages fill one by one
  stages: z.array(z.object({
    state: stageState.default("ready"), unwritten: z.number().default(0), notes_error: z.string().default(""),
    id: z.string(), title: z.string(), outcome: z.string(), author_hours: z.number().nullable(), project: practiceItem.nullable(),
    time: studyTime, interview_time: studyTime,
    modules: z.array(z.object({ id: z.string(), title: z.string(), position: z.number(), concept_ids: z.array(z.string()), interview_ids: z.array(z.string()) })),
  })),
  sources: z.array(z.object({ title: z.string(), url: z.string() })), sources_note: z.string(), author_hours: z.number().nullable(),
  time: studyTime, interview_time: studyTime,
  links: z.array(z.object({ source: z.string(), target: z.string() })),      // module -> module that needs it
  progress: progressSummary,
});
export type CuratedOverview = z.infer<typeof curatedOverview>;
export type CuratedStage = CuratedOverview["stages"][number];

export const outsideLink = z.object({
  concept_slug: z.string(), direction: z.enum(["needs", "unlocks"]), slug: z.string(), title: z.string(),
  module_id: z.string(), module_title: z.string(), stage_id: z.string(), stage_title: z.string(), interview_first: z.boolean(),
});
export type OutsideLink = z.infer<typeof outsideLink>;

export const conceptExtra = z.object({ priority: z.enum(["must", "good", "optional"]).nullable(), interview_first: z.boolean(), practice: z.array(practiceItem) });
export type ConceptExtra = z.infer<typeof conceptExtra>;

export const stageView = z.object({
  stage_id: z.string(), title: z.string(), roadmap: roadmapView, steps: z.array(pathStep), outside: z.array(outsideLink),
  extras: z.record(z.string(), conceptExtra),
});
export type StageView = z.infer<typeof stageView>;

// ---------------------------------------------------------------- where you are (kept in the address, so Back goes up a level)

// `list: "all"` shows the full roadmap for this address only: set when a link leads outside "Interview first", so Back returns to the chosen list.
export type Place = { view: "graph" | "path" | null; stage: string | null; module: string | null; concept: string | null; list: "all" | null };

export const readPlace = (query: { get(name: string): string | null }): Place => {
  const view = query.get("view");
  return {
    view: view === "graph" || view === "path" ? view : null, stage: query.get("stage"), module: query.get("module"), concept: query.get("concept"),
    list: query.get("list") === "all" ? "all" : null,
  };
};

/** "?stage=..&module=.." for a place; "" for the front (all stages, the default view). */
export function placeQuery(place: Place): string {
  const q = new URLSearchParams();
  if (place.view) q.set("view", place.view);
  if (place.list) q.set("list", place.list);
  if (place.stage) q.set("stage", place.stage);
  if (place.stage && place.module) q.set("module", place.module);
  if (place.stage && place.module && place.concept) q.set("concept", place.concept);
  const text = q.toString();
  return text ? `?${text}` : "";
}

// ---------------------------------------------------------------- the cards of the stage and module levels

// `total` 0: a stage with nothing in the list shown. It keeps its place and number; `detail` then says where its topics are.
export type Card = { id: string; number: number; title: string; detail: string; done: number; total: number };
export const NOT_LISTED = "Its topics are in the full roadmap";
/** "3 of 9 done" after the detail, or nothing for a card with nothing to count. */
export const doneLine = (card: Card): string => (card.total ? `${card.done} of ${card.total} done` : "");
export type CardLink = { source: string; target: string };

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const count = (ids: readonly string[], done: ReadonlySet<string>) => ids.filter((id) => done.has(id)).length;

// ---------------------------------------------------------------- the "Interview first" list

export type Only = ReadonlySet<string> | null;

/** The ids marked "Interview first". Empty when the file marks nothing, and then the switch is not shown. */
export const interviewIds = (overview: CuratedOverview): Set<string> => new Set(overview.stages.flatMap((s) => s.modules.flatMap((m) => m.interview_ids)));

const listed = (ids: readonly string[], only: Only): string[] => (only ? ids.filter((id) => only.has(id)) : [...ids]);

export const conceptCount = (overview: CuratedOverview, only: Only = null): number =>
  overview.stages.reduce((n, s) => n + s.modules.reduce((m, x) => m + listed(x.concept_ids, only).length, 0), 0);

/** Ticks counted within the list shown. The ticks themselves are the same for both lists. */
export function listProgress(overview: CuratedOverview, only: Only): ProgressSummary {
  if (!only) return overview.progress;
  const ids = overview.progress.done_concept_ids.filter((id) => only.has(id));
  const total = conceptCount(overview, only);
  return { done: ids.length, total, percent: percentOf(ids.length, total), done_concept_ids: ids };
}

/** Every stage has a card. One with nothing in the list shown says where its topics are, so the numbers never jump. */
export function stageCards(overview: CuratedOverview, only: Only = null): Card[] {
  const done = new Set(overview.progress.done_concept_ids);
  return overview.stages.map((s, i) => {
    const modules = s.modules.filter((m) => listed(m.concept_ids, only).length > 0);
    const ids = modules.flatMap((m) => listed(m.concept_ids, only));
    const detail = ids.length ? `${plural(modules.length, "module")} · ${plural(ids.length, "concept")}` : s.state !== "ready" ? STATE_WORDS[s.state] : NOT_LISTED;
    return { id: s.id, number: i + 1, title: s.title, detail, done: count(ids, done), total: ids.length };
  });
}

/** The part of a title before its colon: short enough for a button. */
export const shortTitle = (title: string): string => title.split(":")[0]!.trim() || title;

export function moduleCards(overview: CuratedOverview, stage: CuratedStage, only: Only = null): Card[] {
  const done = new Set(overview.progress.done_concept_ids);
  return stage.modules.flatMap((m, i) => {
    const ids = listed(m.concept_ids, only);
    if (!ids.length) return [];
    return [{ id: m.id, number: i + 1, title: m.title, detail: plural(ids.length, "concept"), done: count(ids, done), total: ids.length }];
  });
}

/** Which stage needs which: every module link that crosses from one stage to another, once per pair. */
export function stageLinks(overview: CuratedOverview): CardLink[] {
  const stageOf = new Map(overview.stages.flatMap((s) => s.modules.map((m) => [m.id, s.id] as const)));
  const pairs = new Map<string, CardLink>();
  for (const link of overview.links) {
    const source = stageOf.get(link.source), target = stageOf.get(link.target);
    if (source && target && source !== target) pairs.set(`${source}>${target}`, { source, target });
  }
  return [...pairs.values()];
}

export function moduleLinks(overview: CuratedOverview, stage: CuratedStage): CardLink[] {
  const inside = new Set(stage.modules.map((m) => m.id));
  return overview.links.filter((l) => inside.has(l.source) && inside.has(l.target));
}

/** Where each card sits: rows of `columns`, read left to right. `columns` 1 on a phone. */
export const CARD = { width: 250, height: 128, gapX: 70, gapY: 44 } as const;
export const columnsFor = (cards: number, phone: boolean): number => (phone ? 1 : Math.max(1, Math.min(4, Math.ceil(Math.sqrt(cards)))));

export function cardLayout(cards: number, columns: number): { positions: { x: number; y: number; column: number; row: number }[]; width: number; height: number } {
  const positions = Array.from({ length: cards }, (_, i) => {
    const column = i % columns, row = Math.floor(i / columns);
    return { x: column * (CARD.width + CARD.gapX), y: row * (CARD.height + CARD.gapY), column, row };
  });
  const rows = Math.max(1, Math.ceil(cards / columns));
  return { positions, width: Math.min(cards, columns) * (CARD.width + CARD.gapX) - CARD.gapX, height: rows * (CARD.height + CARD.gapY) - CARD.gapY };
}

// ---------------------------------------------------------------- which lines are drawn, and where
// Only cards side by side or one above the other are joined all the time. Any other link is drawn while one of its cards is pointed at or
// focused, and runs through the gaps between the cards, so a line is never hidden behind a third card.

export type Spot = { x: number; y: number; column: number; row: number };
export type Point = { x: number; y: number };

export const nearby = (a: Spot, b: Spot): boolean => Math.abs(a.column - b.column) + Math.abs(a.row - b.row) === 1;

/** The corners of the line from card `a` to card `b`. `columns` is how many the grid has. */
export function routeBetween(a: Spot, b: Spot, columns: number): Point[] {
  const { width: w, height: h, gapX, gapY } = CARD;
  const down = b.row > a.row ? 1 : -1;
  const across = b.column > a.column ? 1 : -1;
  const centre = (s: Spot) => s.x + w / 2, middle = (s: Spot) => s.y + h / 2;
  if (nearby(a, b)) {
    if (a.row === b.row) return [{ x: a.x + (across > 0 ? w : 0), y: middle(a) }, { x: b.x + (across > 0 ? 0 : w), y: middle(b) }];
    return [{ x: centre(a), y: a.y + (down > 0 ? h : 0) }, { x: centre(b), y: b.y + (down > 0 ? 0 : h) }];
  }
  if (a.row === b.row) {                                                       // under the cards in between
    const lane = a.y + h + gapY / 2;
    return [{ x: centre(a), y: a.y + h }, { x: centre(a), y: lane }, { x: centre(b), y: lane }, { x: centre(b), y: b.y + h }];
  }
  const leave = a.y + (down > 0 ? h : 0), lane = leave + down * (gapY / 2);      // the gap between a's row and the next one towards b
  if (Math.abs(b.row - a.row) === 1) return [{ x: centre(a), y: leave }, { x: centre(a), y: lane }, { x: centre(b), y: lane }, { x: centre(b), y: b.y + (down > 0 ? 0 : h) }];
  // further rows: go down (or up) in the gap beside b's column, then into b's side
  const right = a.column === b.column ? b.column < columns - 1 : a.column > b.column;
  const side = b.x + (right ? w : 0), aisle = side + (right ? gapX / 2 : -gapX / 2);
  return [{ x: centre(a), y: leave }, { x: centre(a), y: lane }, { x: aisle, y: lane }, { x: aisle, y: middle(b) }, { x: side, y: middle(b) }];
}

/** What each module needs first, for the path view: in study order, with the stage's name when it is another stage. A needed module that has
 * nothing in the list shown is still named, with `listed` false. */
export type ModuleNeed = { moduleId: string; stageId: string; title: string; where: string; listed: boolean };

export function moduleNeeds(overview: CuratedOverview, stage: CuratedStage, only: Only = null): Map<string, ModuleNeed[]> {
  const all = overview.stages.flatMap((s) => s.modules.map((m) => ({
    moduleId: m.id, stageId: s.id, title: m.title, where: s.id === stage.id ? "" : s.title, listed: listed(m.concept_ids, only).length > 0,
  })));
  return new Map(stage.modules.map((m) => {
    const sources = new Set(overview.links.filter((l) => l.target === m.id).map((l) => l.source));
    return [m.id, all.filter((x) => sources.has(x.moduleId))];
  }));
}

// ---------------------------------------------------------------- the concept level: one module of a loaded stage

/** The stage with its ticks taken from the overview, so a tick made anywhere shows everywhere. */
export const withProgress = (roadmap: RoadmapView, progress: ProgressSummary): RoadmapView => ({ ...roadmap, progress });

/** One module as a small roadmap, for the graph and the path: its concepts in the list shown and the links between them. */
export function moduleRoadmap(roadmap: RoadmapView, moduleId: string, only: Only = null): RoadmapView {
  const concepts = roadmap.concepts.filter((c) => c.module_id === moduleId && (!only || only.has(c.id)));
  const slugs = new Set(concepts.map((c) => c.slug));
  return {
    ...roadmap, modules: roadmap.modules.filter((m) => m.id === moduleId), concepts,
    edges: roadmap.edges.filter((e) => slugs.has(e.source) && slugs.has(e.target)), study_order: roadmap.study_order.filter((s) => slugs.has(s)),
  };
}

/** One module's steps in the file's order, those of the list shown. A "why next" line is written about the step before it in the full module,
 * so it is dropped when that step is not shown. */
export function moduleSteps(steps: readonly PathStep[], moduleId: string, only: Only = null): PathStep[] {
  const full = steps.filter((s) => s.module_id === moduleId).sort((a, b) => a.position - b.position);
  if (!only) return full;
  return full.flatMap((s, i) => {
    if (!only.has(s.concept_id)) return [];
    const before = full[i - 1];
    return [before && !only.has(before.concept_id) ? { ...s, why_next: "" } : s];
  });
}

/** A prerequisite link that the view being shown does not hold: to another module or stage, or to a concept outside "Interview first"
 * (`listed` false). `where` says which. */
export type AwayLink = { slug: string; title: string; where: string; stageId: string; moduleId: string; listed: boolean };
export type Away = { needs: AwayLink[]; unlocks: AwayLink[] };

export function awayLinks(view: StageView, slug: string, only: Only = null): Away {
  const bySlug = new Map(view.roadmap.concepts.map((c) => [c.slug, c]));
  const here = bySlug.get(slug);
  const away: Away = { needs: [], unlocks: [] };
  if (!here) return away;
  const moduleTitle = new Map(view.roadmap.modules.map((m) => [m.id, m.title]));
  const note = (where: string, listedHere: boolean) => [where, listedHere ? "" : "not in Interview first"].filter(Boolean).join(", ");
  for (const e of view.roadmap.edges) {
    if (e.kind !== "prerequisite" || (e.source !== slug && e.target !== slug)) continue;
    const other = bySlug.get(e.source === slug ? e.target : e.source);
    if (!other) continue;
    const inList = !only || only.has(other.id);
    const sameModule = other.module_id === here.module_id;
    if (sameModule && inList) continue;                                        // the view shows it
    const where = sameModule ? "" : moduleTitle.get(other.module_id) ?? "";
    away[e.target === slug ? "needs" : "unlocks"].push({ slug: other.slug, title: other.title, where: note(where, inList), stageId: view.stage_id, moduleId: other.module_id, listed: inList });
  }
  for (const o of view.outside) {
    if (o.concept_slug !== slug) continue;
    const inList = !only || o.interview_first;
    away[o.direction].push({ slug: o.slug, title: o.title, where: note(o.stage_title, inList), stageId: o.stage_id, moduleId: o.module_id, listed: inList });
  }
  return away;
}

/** The instant tick, before the server answers. The total is the whole roadmap's and does not change. */
export function tickOverview(overview: CuratedOverview, conceptId: string, done: boolean): CuratedOverview {
  const ids = new Set(overview.progress.done_concept_ids);
  if (done) ids.add(conceptId); else ids.delete(conceptId);
  const total = overview.progress.total;
  return { ...overview, progress: { done: ids.size, total, percent: percentOf(ids.size, total), done_concept_ids: [...ids] } };
}
