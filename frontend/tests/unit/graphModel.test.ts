/** graphModel.test.ts - layout (columns by prerequisite depth, one lane per module), status, chain, label wrapping, on the real sample roadmap. */
import { describe, expect, it } from "vitest";
import roadmapJson from "../../lib/sample/roadmap.json";
import pathJson from "../../lib/sample/path.json";
import { chainOf, conceptStatus, layoutGraph, wrapTitle } from "@/lib/graphModel";
import { pathView, roadmapView } from "@/lib/schemas";

const roadmap = roadmapView.parse(roadmapJson);
const path = pathView.parse(pathJson);
const layout = layoutGraph(roadmap);

describe("layoutGraph", () => {
  it("places every concept exactly once", () => {
    expect(layout.nodes).toHaveLength(31);
    expect(new Set(layout.nodes.map((n) => n.slug)).size).toBe(31);
  });

  it("puts a prerequisite in an earlier column than the concept that needs it", () => {
    const col = new Map(layout.nodes.map((n) => [n.slug, n.column]));
    for (const e of roadmap.edges) expect(col.get(e.source)!).toBeLessThan(col.get(e.target)!);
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
    expect(layoutGraph(cyclic).nodes).toHaveLength(31);
  });
});

describe("chainOf", () => {
  it("is the concept, everything it needs, and everything it unlocks", () => {
    const chain = chainOf(roadmap, "nlp-foundations.llm-decoding-strategies");
    expect(chain.has("nlp-foundations.llm-decoding-strategies")).toBe(true);
    expect(chain.has("nlp-foundations.transformer-architecture")).toBe(true);            // a prerequisite
    expect(chain.size).toBe(13);
  });
  it("is just the concept when it has no connections", () => {
    expect(chainOf({ ...roadmap, edges: [] }, "nlp-foundations.llm-decoding-strategies").size).toBe(1);
  });
});

describe("conceptStatus", () => {
  const byStatus = (s: string) => path.steps.filter((p) => conceptStatus(p) === s).length;
  it("tells video, article, note apart on real data", () => {
    expect(byStatus("video")).toBe(10);
    expect(byStatus("article") + byStatus("note")).toBe(21);
    expect(byStatus("article")).toBeGreaterThan(0);
    expect(byStatus("note")).toBeGreaterThan(0);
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
