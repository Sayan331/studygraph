/**
 * graphModel.ts - the pure logic behind the knowledge graph (no React): layout, status, prerequisite chain, label wrapping.
 * Why: layout and status rules are the part most likely to be wrong, so they are plain functions with unit tests on the real sample roadmap.
 * Layout (the chosen design): one horizontal lane per module (in module order); inside a lane a concept's column is its prerequisite depth
 * across the whole roadmap, and concepts that share a column stack in rows. Spacing is chosen so a circle and its two-line label never overlap
 * another node.
 */
import type { PathStep, RoadmapView } from "./schemas";

export const COLUMN_W = 200;
export const ROW_H = 84;
export const LANE_TITLE_H = 34;
export const LANE_PAD = 14;
export const LEFT = 40;

export type LayoutNode = { slug: string; id: string; column: number; row: number; moduleIndex: number; x: number; y: number; radius: number };
export type Lane = { moduleId: string; title: string; index: number; x: number; y: number; width: number; height: number };
export type GraphLayout = { nodes: LayoutNode[]; lanes: Lane[]; width: number; height: number; minColumnGap: number; minRowGap: number };

export const radiusFor = (level: string): number => (level === "advanced" ? 24 : level === "foundation" ? 18 : 21);

/** An "alternative_to" link says two concepts can stand in for each other, not that one comes first: layout and chain leave it out. */
export const saysOrder = (e: RoadmapView["edges"][number]): boolean => e.kind !== "alternative_to";

export function layoutGraph(roadmap: RoadmapView): GraphLayout {
  const modules = [...roadmap.modules].sort((a, b) => a.position - b.position);
  const moduleIndex = new Map(modules.map((m, i) => [m.id, i]));
  const parents = new Map<string, string[]>();
  for (const c of roadmap.concepts) parents.set(c.slug, []);
  for (const e of roadmap.edges.filter(saysOrder)) parents.get(e.target)?.push(e.source);

  const column = new Map<string, number>();
  const visiting = new Set<string>();
  const depth = (slug: string): number => {
    const known = column.get(slug);
    if (known !== undefined) return known;
    if (visiting.has(slug)) return 0;                      // a cycle (should not happen): break it instead of looping forever
    visiting.add(slug);
    const d = 1 + Math.max(-1, ...(parents.get(slug) ?? []).map(depth));
    visiting.delete(slug);
    column.set(slug, d);
    return d;
  };
  for (const c of roadmap.concepts) depth(c.slug);
  const maxColumn = Math.max(0, ...column.values());

  const rowOf = new Map<string, number>();
  const rowsInLane: number[] = modules.map(() => 1);
  modules.forEach((m, mi) => {
    const taken = new Set<string>();
    const inModule = roadmap.concepts.filter((c) => c.module_id === m.id).sort((a, b) => (column.get(a.slug)! - column.get(b.slug)!) || a.slug.localeCompare(b.slug));
    for (const c of inModule) {
      let r = 0;
      while (taken.has(`${column.get(c.slug)}:${r}`)) r++;
      taken.add(`${column.get(c.slug)}:${r}`);
      rowOf.set(c.slug, r);
      rowsInLane[mi] = Math.max(rowsInLane[mi]!, r + 1);
    }
  });

  const width = LEFT + (maxColumn + 1) * COLUMN_W + 20;
  const lanes: Lane[] = [];
  let y = 16;
  modules.forEach((m, i) => {
    const height = LANE_TITLE_H + rowsInLane[i]! * ROW_H + 18;      // room under the last row so two-line labels never touch the lane edge
    lanes.push({ moduleId: m.id, title: m.title, index: i, x: 6, y, width: width - 12, height });
    y += height + LANE_PAD;
  });

  const nodes: LayoutNode[] = roadmap.concepts.map((c) => {
    const mi = moduleIndex.get(c.module_id) ?? 0;
    const lane = lanes[mi]!;
    const col = column.get(c.slug)!, row = rowOf.get(c.slug) ?? 0;
    return { slug: c.slug, id: c.id, column: col, row, moduleIndex: mi, x: LEFT + col * COLUMN_W + COLUMN_W / 2, y: lane.y + LANE_TITLE_H + row * ROW_H + 30, radius: radiusFor(c.level) };
  });
  return { nodes, lanes, width, height: y, minColumnGap: COLUMN_W - 8, minRowGap: ROW_H - 8 };
}

/** The concept, everything it needs (ancestors) and everything it unlocks (descendants). */
export function chainOf(roadmap: Pick<RoadmapView, "edges">, slug: string): Set<string> {
  const out = new Set([slug]);
  for (const [from, to] of [["source", "target"], ["target", "source"]] as const) {
    const todo = [slug];
    while (todo.length) {
      const here = todo.pop()!;
      for (const e of roadmap.edges.filter(saysOrder)) if (e[to] === here && !out.has(e[from])) { out.add(e[from]); todo.push(e[from]); }
    }
  }
  return out;
}

export type ConceptStatus = "video" | "article" | "note" | "pending";

/** What a concept has: a video segment, only articles, only a written note, or nothing prepared yet. */
export function conceptStatus(step: Pick<PathStep, "segments" | "fallback"> | undefined): ConceptStatus {
  if (!step) return "pending";
  if (step.segments.length > 0) return "video";
  if (step.fallback.some((f) => f.kind === "article")) return "article";
  if (step.fallback.length > 0) return "note";
  return "pending";
}

/** Title in at most two lines, split as evenly as possible; the full title is never cut (the layout leaves room for it). */
export function wrapTitle(title: string): string[] {
  const words = title.split(/\s+/).filter(Boolean);
  const whole = words.join(" ");
  if (whole.length <= 16 || words.length < 2) return [whole];
  let best: string[] = [whole], bestWidth = whole.length;
  for (let i = 1; i < words.length; i++) {
    const a = words.slice(0, i).join(" "), b = words.slice(i).join(" ");
    if (Math.max(a.length, b.length) < bestWidth) { best = [a, b]; bestWidth = Math.max(a.length, b.length); }
  }
  return best;
}

/** One line to draw per pair of concepts. A pair can carry two edges (say "prerequisite" and "alternative_to"); two lines would lie on top of
 * each other and share one React key. The edge that says an order wins over an "alternative_to". */
export function drawnEdges(roadmap: Pick<RoadmapView, "edges">): RoadmapView["edges"] {
  const ordered = [...roadmap.edges].sort((a, b) => Number(saysOrder(a)) - Number(saysOrder(b)));       // later entries win in a Map
  return [...new Map(ordered.map((e) => [`${e.source}->${e.target}`, e])).values()];
}

/** What a concept needs first and what it unlocks. Only prerequisite edges say that: an "alternative_to" concept may well be studied later. */
export function neighbours(roadmap: Pick<RoadmapView, "edges">, slug: string): { needs: string[]; unlocks: string[] } {
  const before = roadmap.edges.filter((e) => e.kind === "prerequisite");
  return { needs: before.filter((e) => e.target === slug).map((e) => e.source), unlocks: before.filter((e) => e.source === slug).map((e) => e.target) };
}
