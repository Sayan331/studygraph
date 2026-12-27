/**
 * curated.test.ts - the pure rules of a curated roadmap's screens: the cards of each level, the links between them, one module as a small
 * roadmap, the links that leave it, the address, and the instant tick.
 */
import { describe, expect, it } from "vitest";
import { awayLinks, CARD, cardLayout, columnsFor, conceptCount, interviewIds, listProgress, moduleCards, moduleLinks, moduleNeeds, moduleRoadmap, moduleSteps, nearby, doneLine, NOT_LISTED, placeQuery, readPlace, routeBetween, shortTitle, stageCards, stageLinks, tickOverview, type CuratedOverview, type Point, type Spot, type StageView } from "@/lib/curated";
import { durationText, hoursFigure, totalText } from "@/lib/format";
import { practiceBlocks } from "@/lib/notes";
import type { PathStep } from "@/lib/schemas";

const time = { video_minutes: 0, practice_minutes: 0, articles: 0 };
const stageTexts = { state: "ready" as const, unwritten: 0, notes_error: "", outcome: "", author_hours: null, project: null, time, interview_time: time };
const overview: CuratedOverview = {
  id: "r", title: "T", topics: ["t"], is_sample: false, built: false, sources: [], sources_note: "", author_hours: null, time, interview_time: time,
  stages: [
    { id: "s1", title: "One", ...stageTexts, modules: [{ id: "m1", title: "A", position: 1, concept_ids: ["c1", "c2"], interview_ids: ["c2"] }, { id: "m2", title: "B", position: 2, concept_ids: ["c3"], interview_ids: [] }] },
    { id: "s2", title: "Two", ...stageTexts, modules: [{ id: "m3", title: "C", position: 3, concept_ids: ["c4"], interview_ids: ["c4"] }] },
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
  stage_id: "s1", title: "One", steps: [], extras: {},
  roadmap: {
    id: "r", title: "T", topics: ["t"], status: "ready", learner_profile: null, latest_job: null, is_sample: false,
    modules: [{ id: "m1", title: "A", position: 1 }, { id: "m2", title: "B", position: 2 }],
    concepts: [concept("c1", "m1"), concept("c2", "m1"), concept("c3", "m2")],
    edges: [{ source: "c1", target: "c2", kind: "prerequisite" }, { source: "c2", target: "c3", kind: "prerequisite" }, { source: "c1", target: "c3", kind: "uses" }],
    study_order: ["c1", "c2", "c3"], progress: { done: 0, total: 4, percent: 0, done_concept_ids: [] },
  },
  outside: [{ concept_slug: "c3", direction: "unlocks", slug: "c4", title: "C4", module_id: "m3", module_title: "C", stage_id: "s2", stage_title: "Two", interview_first: false }],
};

describe("one module", () => {
  it("keeps only its own concepts and the links between them", () => {
    const small = moduleRoadmap(stage.roadmap, "m1");
    expect([small.concepts.map((c) => c.slug), small.edges.map((e) => `${e.source}>${e.target}`), small.study_order, small.modules.length]).toEqual([["c1", "c2"], ["c1>c2"], ["c1", "c2"], 1]);
  });

  it("lists prerequisites that lead to another module or another stage, with where they are", () => {
    expect(awayLinks(stage, "c3")).toEqual({
      needs: [{ slug: "c2", title: "C2", where: "A", stageId: "s1", moduleId: "m1", listed: true }],
      unlocks: [{ slug: "c4", title: "C4", where: "Two", stageId: "s2", moduleId: "m3", listed: true }],
    });
    expect(awayLinks(stage, "c1")).toEqual({ needs: [], unlocks: [] });            // its only links stay in the module or are not prerequisites
  });
});

describe("the address and the tick", () => {
  it("writes and reads where you are, never a module without its stage", () => {
    const place = { view: "path" as const, stage: "s1", module: "m1", concept: "a.b", list: null };
    expect(readPlace(new URLSearchParams(placeQuery(place)))).toEqual(place);
    expect(placeQuery({ view: null, list: null, stage: null, module: "m1", concept: "c" })).toBe("");
    expect(readPlace(new URLSearchParams("view=nonsense")).view).toBeNull();
  });

  it("ticks without changing the total", () => {
    expect(tickOverview(overview, "c2", true).progress).toEqual({ done: 3, total: 4, percent: 75, done_concept_ids: ["c1", "c4", "c2"] });
    expect(tickOverview(overview, "c1", false).progress.done).toBe(1);
    expect(overview.progress.done).toBe(2);
  });
});

/** Does a straight piece of a line go inside a card (not merely along or up to its edge)? Pieces are horizontal or vertical. */
function enters(a: Point, b: Point, card: Spot): boolean {
  const overlaps = (from: number, to: number, start: number, size: number) => Math.min(from, to) < start + size && Math.max(from, to) > start;
  if (a.x === b.x) return a.x > card.x && a.x < card.x + CARD.width && overlaps(a.y, b.y, card.y, CARD.height);
  return a.y > card.y && a.y < card.y + CARD.height && overlaps(a.x, b.x, card.x, CARD.width);
}

describe("lines between cards", () => {
  it("joins only side by side or one above the other all the time", () => {
    const at = cardLayout(9, 3).positions;
    expect([nearby(at[0]!, at[1]!), nearby(at[1]!, at[4]!), nearby(at[0]!, at[2]!), nearby(at[0]!, at[4]!), nearby(at[2]!, at[3]!)]).toEqual([true, true, false, false, false]);
  });

  it("never runs into any card, for any two cards of any grid", () => {
    for (const columns of [1, 2, 3, 4]) {
      for (const cards of [2, 5, 11, 16, 65]) {
        const at = cardLayout(cards, columns).positions;
        for (let i = 0; i < cards; i++) {
          for (let j = 0; j < cards; j++) {
            if (i === j) continue;
            const route = routeBetween(at[i]!, at[j]!, columns);
            route.slice(1).forEach((point, n) => {
              const from = route[n]!;
              expect(from.x === point.x || from.y === point.y, `${columns} columns, ${i}->${j}: a slanted piece`).toBe(true);
              expect(at.findIndex((card) => enters(from, point, card)), `${columns} columns, ${cards} cards, ${i}->${j}`).toBe(-1);
            });
          }
        }
      }
    }
  });

  it("ends on the edge of the card that needs it", () => {
    const at = cardLayout(8, 1).positions;
    const end = routeBetween(at[0]!, at[5]!, 1).at(-1)!;
    expect(end).toEqual({ x: at[5]!.x, y: at[5]!.y + CARD.height / 2 });
  });
});

describe("what a module needs first", () => {
  it("lists the modules in study order, naming the stage only when it is another one", () => {
    const needs = moduleNeeds(overview, overview.stages[1]!);
    expect(needs.get("m3")).toEqual([{ moduleId: "m1", stageId: "s1", title: "A", where: "One", listed: true }, { moduleId: "m2", stageId: "s1", title: "B", where: "One", listed: true }]);
    expect(moduleNeeds(overview, overview.stages[0]!).get("m2")).toEqual([{ moduleId: "m1", stageId: "s1", title: "A", where: "", listed: true }]);
    expect(moduleNeeds(overview, overview.stages[0]!).get("m1")).toEqual([]);
  });
});

describe("Interview first", () => {
  const only = interviewIds(overview);

  it("leaves out modules with nothing marked and keeps the others' numbers", () => {
    expect([...only]).toEqual(["c2", "c4"]);
    expect(stageCards(overview, only).map((c) => [c.number, c.detail, c.done, c.total])).toEqual([[1, "1 module · 1 concept", 0, 1], [2, "1 module · 1 concept", 1, 1]]);
    expect(moduleCards(overview, overview.stages[0]!, only).map((c) => [c.number, c.id, c.total])).toEqual([[1, "m1", 1]]);
  });

  it("keeps a stage with nothing marked, in its place, saying where its topics are", () => {
    const none = { ...overview, stages: [overview.stages[0]!, { ...overview.stages[1]!, modules: [{ ...overview.stages[1]!.modules[0]!, interview_ids: [] }] }, overview.stages[0]!] };
    const cards = stageCards(none, interviewIds(none));
    expect(cards.map((c) => [c.number, c.total])).toEqual([[1, 1], [2, 0], [3, 1]]);
    expect([cards[1]!.detail, doneLine(cards[1]!), doneLine(cards[0]!)]).toEqual([NOT_LISTED, "", "0 of 1 done"]);
    expect(stageCards(none)[1]!.total).toBe(1);                      // the full roadmap shows it as always
  });

  it("shortens a long roadmap title for a button", () => {
    expect([shortTitle("Networks: from cables to the web"), shortTitle("Networks"), shortTitle(": odd")]).toEqual(["Networks", "Networks", ": odd"]);
  });

  it("counts the same ticks within the list", () => {
    expect([conceptCount(overview), conceptCount(overview, only)]).toEqual([4, 2]);
    expect(listProgress(overview, only)).toEqual({ done: 1, total: 2, percent: 50, done_concept_ids: ["c4"] });
    expect(listProgress(overview, null)).toBe(overview.progress);
  });

  it("still names a needed module that has nothing marked", () => {
    expect(moduleNeeds(overview, overview.stages[1]!, only).get("m3")!.map((n) => [n.title, n.listed])).toEqual([["A", true], ["B", false]]);
  });

  it("names a prerequisite outside the list, in the same module or elsewhere", () => {
    expect(moduleRoadmap(stage.roadmap, "m1", only).concepts.map((c) => c.slug)).toEqual(["c2"]);
    expect(awayLinks(stage, "c2", only).needs).toEqual([{ slug: "c1", title: "C1", where: "not in Interview first", stageId: "s1", moduleId: "m1", listed: false }]);
    expect(awayLinks(stage, "c3", only).needs).toEqual([{ slug: "c2", title: "C2", where: "A", stageId: "s1", moduleId: "m1", listed: true }]);
    expect(awayLinks(stage, "c3", only).unlocks.map((a) => [a.where, a.listed])).toEqual([["Two, not in Interview first", false]]);
  });

  it("keeps the file's order and drops a why-next line whose previous step is hidden", () => {
    const step = (id: string, position: number) => ({ concept_id: id, module_id: "m1", position, why_next: `after ${position - 1}` }) as PathStep;
    const steps = [step("c3", 3), step("c1", 1), step("c2", 2), step("c4", 4)];
    expect(moduleSteps(steps, "m1").map((s) => s.concept_id)).toEqual(["c1", "c2", "c3", "c4"]);
    expect(moduleSteps(steps, "m1", new Set(["c4", "c1", "c3"])).map((s) => [s.concept_id, s.why_next])).toEqual([["c1", "after 0"], ["c3", ""], ["c4", "after 3"]]);
  });

  it("keeps the full-roadmap visit in the address", () => {
    const place = { view: null, stage: "s1", module: "m1", concept: null, list: "all" as const };
    expect(readPlace(new URLSearchParams(placeQuery(place)))).toEqual(place);
  });
});

describe("texts", () => {
  it("writes totals in whole hours with separators, and never a decimal hour", () => {
    expect([totalText(25), totalText(90), totalText(2202), totalText(48_730)]).toEqual(["25 min", "2 h", "37 h", "812 h"]);
    expect([durationText(25), durationText(60), durationText(90), durationText(720)]).toEqual(["25 min", "1 h", "90 min", "12 h"]);
    expect(hoursFigure(1113)).toBe("1,113 h");
  });

  it("keeps code together with its empty and unindented lines", () => {
    const blocks = practiceBlocks("Repair it. With the data below:\n\nimport time\n\nclass A:\n    pass\n\nprint(A)\n    # end\n\nThen say why.\n1. One.\n2. Two.");
    expect(blocks.map((b) => b.kind)).toEqual(["text", "code", "text", "list"]);
    expect(blocks[1]).toEqual({ kind: "code", text: "import time\n\nclass A:\n    pass\n\nprint(A)\n    # end" });
    expect(practiceBlocks("Make the table.\n\ncreate table t (a int);\ninsert into t values (1);").map((b) => b.kind)).toEqual(["text", "code"]);
    expect(practiceBlocks("With a pencil: draw the table first.").map((b) => b.kind)).toEqual(["text"]);
  });
});
