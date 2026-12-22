/** graphModel.test.ts - layout (columns by prerequisite depth, one lane per module), status, chain, label wrapping, on the real sample roadmap. */
import { describe, expect, it } from "vitest";
import roadmapJson from "../../lib/sample/roadmap.json";
import pathJson from "../../lib/sample/path.json";
import { chainOf, conceptStatus, drawnEdges, layoutGraph, neighbours, wrapTitle } from "@/lib/graphModel";
import { pathView, roadmapView } from "@/lib/schemas";

const roadmap = roadmapView.parse(roadmapJson);
const path = pathView.parse(pathJson);
const layout = layoutGraph(roadmap);

describe("layoutGraph", () => {
  it("places every concept exactly once", () => {
    expect(layout.nodes).toHaveLength(26);
    expect(new Set(layout.nodes.map((n) => n.slug)).size).toBe(26);
  });

  it("puts a prerequisite in an earlier column than the concept that needs it", () => {
    const col = new Map(layout.nodes.map((n) => [n.slug, n.column]));
    for (const e of roadmap.edges.filter((x) => x.kind !== "alternative_to")) expect(col.get(e.source)!).toBeLessThan(col.get(e.target)!);
  });

  it("never puts two nodes of one module at the same column and row", () => {
    const seen = new Set<string>();
    for (const n of layout.nodes) {
      const k = `${n.moduleIndex}:${n.column}:${n.row}`;
      expect(seen.has(k)).toBe(false);
      seen.add(k);
    }
  });

  it("keeps every node's circle and two-line label clear of any other node (no overlap)", () => {
    for (const a of layout.nodes) for (const b of layout.nodes) {
      if (a === b) continue;
      const dx = Math.abs(a.x - b.x), dy = Math.abs(a.y - b.y);
      expect(dx >= layout.minColumnGap || dy >= layout.minRowGap).toBe(true);
    }
  });

  it("makes one lane per module, in module order, stacked without overlap and containing their nodes", () => {
    expect(layout.lanes.map((l) => l.title)).toEqual([...roadmap.modules].sort((a, b) => a.position - b.position).map((m) => m.title));
    for (let i = 1; i < layout.lanes.length; i++) expect(layout.lanes[i]!.y).toBeGreaterThanOrEqual(layout.lanes[i - 1]!.y + layout.lanes[i - 1]!.height);
    for (const n of layout.nodes) {
      const lane = layout.lanes[n.moduleIndex]!;
      expect(n.y).toBeGreaterThan(lane.y);
      expect(n.y).toBeLessThan(lane.y + lane.height);
    }
  });

  it("survives a cycle in the edges without hanging", () => {
    const cyclic = { ...roadmap, edges: [...roadmap.edges, { source: roadmap.edges[0]!.target, target: roadmap.edges[0]!.source, kind: "prerequisite" }] };
    expect(layoutGraph(cyclic).nodes).toHaveLength(26);
  });
});

describe("edges of one pair and of different kinds (the sample has both)", () => {
  const bm25 = "retrieval-techniques.bm25-keyword-search", vectors = "retrieval-techniques.cosine-similarity-knn";

  it("draws one line per pair, so no two lines share a key", () => {
    const keys = drawnEdges(roadmap).map((e) => `${e.source}->${e.target}`);
    expect(new Set(keys).size).toBe(keys.length);
    expect(keys.length).toBeLessThan(roadmap.edges.length);
  });
  it("does not treat an alternative as a prerequisite: BM25 is drawn before Vector Similarity, as it is studied", () => {
    const col = new Map(layout.nodes.map((n) => [n.slug, n.column]));
    expect(roadmap.study_order.indexOf(bm25)).toBeLessThan(roadmap.study_order.indexOf(vectors));
    expect(col.get(bm25)!).toBeLessThan(col.get(vectors)!);
    expect(chainOf({ edges: [{ source: "a", target: "b", kind: "alternative_to" }] }, "b")).toEqual(new Set(["b"]));
  });
  it("keeps the edge that says an order when one pair also has an alternative", () => {
    const pair = [{ source: "a", target: "b", kind: "prerequisite" }, { source: "a", target: "b", kind: "alternative_to" }];
    for (const edges of [pair, [...pair].reverse()]) expect(drawnEdges({ edges })).toEqual([pair[0]]);
  });
  it("names only prerequisites as needed first, never an alternative that is studied later", () => {
    expect(roadmap.edges.some((e) => e.kind === "alternative_to" && e.source === vectors && e.target === bm25)).toBe(true);
    expect(neighbours(roadmap, bm25).needs).not.toContain(vectors);
    for (const c of roadmap.concepts) {
      const { needs, unlocks } = neighbours(roadmap, c.slug);
      expect(new Set(needs).size).toBe(needs.length);
      for (const n of needs) expect(roadmap.study_order.indexOf(n)).toBeLessThan(roadmap.study_order.indexOf(c.slug));
      for (const u of unlocks) expect(roadmap.study_order.indexOf(u)).toBeGreaterThan(roadmap.study_order.indexOf(c.slug));
    }
  });
});

describe("chainOf", () => {
  it("is the concept, everything it needs, and everything it unlocks", () => {
    const chain = chainOf(roadmap, "nlp-llm-foundations.transformer-architecture-overview");
    expect(chain.has("nlp-llm-foundations.transformer-architecture-overview")).toBe(true);
    expect(chain.has("nlp-llm-foundations.word-embeddings")).toBe(true);                 // a prerequisite
    expect(chain.size).toBe(15);
  });
  it("is just the concept when it has no connections", () => {
    expect(chainOf({ ...roadmap, edges: [] }, "nlp-llm-foundations.transformer-architecture-overview").size).toBe(1);
  });
});

describe("conceptStatus", () => {
  const byStatus = (s: string) => path.steps.filter((p) => conceptStatus(p) === s).length;
  it("tells video, article, note apart on real data", () => {
    expect(byStatus("video")).toBe(19);
    expect(byStatus("article")).toBe(7);
    expect(byStatus("note")).toBe(0);
  });
  it("calls a step with only a written note a note (the sample has none, so one is made here)", () => {
    const step = path.steps.find((s) => s.segments.length === 0)!;
    expect(conceptStatus({ segments: [], fallback: [{ ...step.fallback[0]!, kind: "note" }] })).toBe("note");
  });
  it("is pending when there is no step for the concept yet", () => {
    expect(conceptStatus(undefined)).toBe("pending");
  });
});

describe("wrapTitle", () => {
  it("wraps to at most two lines and never drops words", () => {
    for (const c of roadmap.concepts) {
      const lines = wrapTitle(c.title);
      expect(lines.length).toBeLessThanOrEqual(2);
      expect(lines.join(" ")).toBe(c.title);
    }
  });
  it("keeps every line narrow enough for one column (at most 28 characters, about 185 px at 13 px) on the real titles", () => {
    for (const c of roadmap.concepts) for (const line of wrapTitle(c.title)) expect(line.length).toBeLessThanOrEqual(28);
  });
  it("keeps a short title on one line", () => expect(wrapTitle("Tokens")).toEqual(["Tokens"]));
});
