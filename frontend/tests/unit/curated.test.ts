/**
 * curated.test.ts - the pure rules of a curated roadmap's screens: the cards of each level, the links between them, one module as a small
 * roadmap, the links that leave it, the address, and the instant tick.
 */
import { describe, expect, it } from "vitest";
import { awayLinks, cardLayout, columnsFor, moduleCards, moduleLinks, moduleRoadmap, placeQuery, readPlace, stageCards, stageLinks, tickOverview, type CuratedOverview, type StageView } from "@/lib/curated";

const overview: CuratedOverview = {
  id: "r", title: "T", topics: ["t"], is_sample: false,
  stages: [
    { id: "s1", title: "One", modules: [{ id: "m1", title: "A", position: 1, concept_ids: ["c1", "c2"] }, { id: "m2", title: "B", position: 2, concept_ids: ["c3"] }] },
    { id: "s2", title: "Two", modules: [{ id: "m3", title: "C", position: 3, concept_ids: ["c4"] }] },
  ],
  links: [{ source: "m1", target: "m2" }, { source: "m1", target: "m3" }, { source: "m2", target: "m3" }],
  progress: { done: 2, total: 4, percent: 50, done_concept_ids: ["c1", "c4"] },
};

describe("cards and links", () => {
  it("counts modules, concepts and ticks per stage and per module", () => {
    expect(stageCards(overview).map((c) => [c.number, c.detail, c.done, c.total])).toEqual([[1, "2 modules · 3 concepts", 1, 3], [2, "1 module · 1 concept", 1, 1]]);
    expect(moduleCards(overview, overview.stages[0]!).map((c) => [c.id, c.detail, c.done, c.total])).toEqual([["m1", "2 concepts", 1, 2], ["m2", "1 concept", 0, 1]]);
  });

  it("joins module links into one link per pair of stages, and keeps module links inside their stage", () => {
    expect(stageLinks(overview)).toEqual([{ source: "s1", target: "s2" }]);
    expect(moduleLinks(overview, overview.stages[0]!)).toEqual([{ source: "m1", target: "m2" }]);
  });

  it("lays cards in rows, one column on a phone", () => {
    expect([columnsFor(16, false), columnsFor(7, false), columnsFor(2, false), columnsFor(1, false), columnsFor(16, true)]).toEqual([4, 3, 2, 1, 1]);
    const layout = cardLayout(5, 4);
    expect([layout.positions[4]!.row, layout.positions[4]!.column, layout.width, layout.height]).toEqual([1, 0, 4 * 320 - 70, 2 * 172 - 44]);
  });
});

const concept = (slug: string, module_id: string) => ({ id: slug, slug, title: slug.toUpperCase(), module_id, level: "core" as const, description: "d", why_it_matters: "w", relates_to_summary: "r", key_terms: [], interview_questions: [], est_minutes: null, market_weight: 0.5 });
const stage: StageView = {
  stage_id: "s1", title: "One", steps: [],
  roadmap: {
    id: "r", title: "T", topics: ["t"], status: "ready", learner_profile: null, latest_job: null, is_sample: false,
    modules: [{ id: "m1", title: "A", position: 1 }, { id: "m2", title: "B", position: 2 }],
    concepts: [concept("c1", "m1"), concept("c2", "m1"), concept("c3", "m2")],
    edges: [{ source: "c1", target: "c2", kind: "prerequisite" }, { source: "c2", target: "c3", kind: "prerequisite" }, { source: "c1", target: "c3", kind: "uses" }],
    study_order: ["c1", "c2", "c3"], progress: { done: 0, total: 4, percent: 0, done_concept_ids: [] },
  },
  outside: [{ concept_slug: "c3", direction: "unlocks", slug: "c4", title: "C4", module_id: "m3", module_title: "C", stage_id: "s2", stage_title: "Two" }],
};

describe("one module", () => {
  it("keeps only its own concepts and the links between them", () => {
    const small = moduleRoadmap(stage.roadmap, "m1");
    expect([small.concepts.map((c) => c.slug), small.edges.map((e) => `${e.source}>${e.target}`), small.study_order, small.modules.length]).toEqual([["c1", "c2"], ["c1>c2"], ["c1", "c2"], 1]);
  });

  it("lists prerequisites that lead to another module or another stage, with where they are", () => {
    expect(awayLinks(stage, "c3")).toEqual({
      needs: [{ slug: "c2", title: "C2", where: "A", stageId: "s1", moduleId: "m1" }],
      unlocks: [{ slug: "c4", title: "C4", where: "Two", stageId: "s2", moduleId: "m3" }],
    });
    expect(awayLinks(stage, "c1")).toEqual({ needs: [], unlocks: [] });            // its only links stay in the module or are not prerequisites
  });
});

describe("the address and the tick", () => {
  it("writes and reads where you are, never a module without its stage", () => {
    const place = { view: "path" as const, stage: "s1", module: "m1", concept: "a.b" };
    expect(readPlace(new URLSearchParams(placeQuery(place)))).toEqual(place);
    expect(placeQuery({ view: null, stage: null, module: "m1", concept: "c" })).toBe("");
    expect(readPlace(new URLSearchParams("view=nonsense")).view).toBeNull();
  });

  it("ticks without changing the total", () => {
    expect(tickOverview(overview, "c2", true).progress).toEqual({ done: 3, total: 4, percent: 75, done_concept_ids: ["c1", "c4", "c2"] });
    expect(tickOverview(overview, "c1", false).progress.done).toBe(1);
    expect(overview.progress.done).toBe(2);
  });
});
