/** progress.test.ts - the pure progress logic: the same rounded-down percentage as the server, the optimistic update, the schemas. */
import { describe, expect, it } from "vitest";
import roadmapJson from "../../lib/sample/roadmap.json";
import pathJson from "../../lib/sample/path.json";
import { doneIdSet, percentOf, progressLine, withDone } from "@/lib/progress";
import { pathView, progressSaved, roadmapList, roadmapView } from "@/lib/schemas";

const roadmap = roadmapView.parse(roadmapJson);
const [a, b] = [roadmap.concepts[0]!.id, roadmap.concepts[1]!.id];

describe("percentOf (must match backend percent_of)", () => {
  it("rounds down and never shows 100% early", () => {
    expect(percentOf(0, 0)).toBe(0);
    expect(percentOf(1, 3)).toBe(33);
    expect(percentOf(2, 3)).toBe(66);
    expect(percentOf(199, 200)).toBe(99);
    expect(percentOf(3, 3)).toBe(100);
    expect(percentOf(5, 3)).toBe(100);
    expect(percentOf(-1, 3)).toBe(0);
  });
});

describe("withDone (the optimistic update)", () => {
  it("ticks a concept: id added, count and percent follow, the input is not changed", () => {
    const next = withDone(roadmap, a, true);
    expect(next.progress.done_concept_ids).toEqual([a]);
    expect([next.progress.done, next.progress.total, next.progress.percent]).toEqual([1, 31, 3]);
    expect(roadmap.progress.done).toBe(0);
  });
  it("is idempotent and can untick", () => {
    const twice = withDone(withDone(roadmap, a, true), a, true);
    expect(twice.progress.done).toBe(1);
    const both = withDone(twice, b, true);
    expect(doneIdSet(both.progress)).toEqual(new Set([a, b]));
    const back = withDone(both, a, false);
    expect(back.progress.done_concept_ids).toEqual([b]);
    expect(back.progress.done).toBe(1);
  });
  it("uses the roadmap's own concept count as the total, so an empty roadmap is 0%", () => {
    const empty = { ...roadmap, concepts: [], progress: { done: 0, total: 0, percent: 0, done_concept_ids: [] } };
    expect(withDone(empty, a, true).progress.percent).toBe(0);
  });
});

describe("progressLine", () => {
  it("says it in plain words", () => {
    expect(progressLine({ done: 0, total: 31, percent: 0, done_concept_ids: [] })).toBe("0 of 31 concepts done");
    expect(progressLine({ done: 1, total: 31, percent: 3, done_concept_ids: [] })).toBe("1 of 31 concepts done · 3%");
    expect(progressLine({ done: 1, total: 1, percent: 100, done_concept_ids: [] })).toBe("1 of 1 concept done · 100%");
  });
});

describe("schemas", () => {
  it("accept a reply from an older server with no progress fields (defaults: nothing done)", () => {
    expect(roadmap.progress).toEqual({ done: 0, total: 0, percent: 0, done_concept_ids: [] });
    const path = pathView.parse(pathJson);
    expect(path.steps.every((s) => s.done === false)).toBe(true);
    expect(path.progress.done).toBe(0);
  });
  it("accept the progress the new server sends", () => {
    const withProgress = roadmapView.parse({ ...roadmapJson, progress: { done: 1, total: 31, percent: 3, done_concept_ids: [a] } });
    expect(withProgress.progress.done_concept_ids).toEqual([a]);
    const path = pathView.parse({ ...pathJson, steps: pathJson.steps.map((s, i) => ({ ...s, done: i === 0 })), progress: { done: 1, total: 31, percent: 3, done_concept_ids: [] } });
    expect(path.steps[0]!.done).toBe(true);
  });
  it("parse the PUT answer and the roadmap list", () => {
    const saved = progressSaved.parse({ concept_id: a, done: true, updated_at: "2026-12-20T12:00:00Z", progress: { done: 1, total: 31, percent: 3, done_concept_ids: [a] } });
    expect(saved.progress.percent).toBe(3);
    const list = roadmapList.parse({ roadmaps: [{ id: a, title: "RAG", topics: ["RAG"], status: "ready", created_at: "2026-12-19T09:00:00Z", modules: 7, prepared_modules: 2, concepts: 31, done: 4, percent: 12 }] });
    expect(list.roadmaps[0]!.prepared_modules).toBe(2);
    expect(() => roadmapList.parse({ roadmaps: [{ id: a }] })).toThrow();
  });
});
