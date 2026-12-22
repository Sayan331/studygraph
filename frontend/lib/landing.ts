/**
 * landing.ts - the data behind the landing page, taken from the bundled real sample roadmap (lib/sample/*.json, exported from roadmap
 * 95b3e170... on 22 Dec 2026) and from measured figures in our own reports.
 * Why: the rule here is "ONLY true, measured figures". Numbers that can be derived from the sample are computed from it here (and unit-tested),
 * so they cannot drift from the data; the rest are constants that each carry the report they come from.
 */
import pathJson from "./sample/path.json";
import roadmapJson from "./sample/roadmap.json";
import { pathView, roadmapView, type PathStep, type RoadmapView } from "./schemas";

export const sampleRoadmap: RoadmapView = roadmapView.parse(roadmapJson);
export const samplePath = pathView.parse(pathJson);

/** The concept lit in the hero picture: its chain runs through its whole module (text cleaning -> embeddings -> transformer -> tokens -> APIs). */
export const HERO_CONCEPT = "nlp-llm-foundations.transformer-architecture-overview";

/** The module drawn on the landing page is the one holding HERO_CONCEPT. The sample's first module is Python basics, which shows little of what
 * the app does. */
export function featuredModule(r: RoadmapView = sampleRoadmap): RoadmapView["modules"][number] {
  const moduleId = r.concepts.find((c) => c.slug === HERO_CONCEPT)?.module_id;
  return r.modules.find((m) => m.id === moduleId) ?? r.modules.slice().sort((a, b) => a.position - b.position)[0]!;
}

/** Slugs of that module's concepts: what the hero and the step-2 card fit on screen. */
export function featuredSlugs(r: RoadmapView = sampleRoadmap): string[] {
  const id = featuredModule(r).id;
  return r.concepts.filter((c) => c.module_id === id).map((c) => c.slug);
}

/** A roadmap reduced to some modules (concepts, edges and order), for the small graph in the "We map the concepts" card. */
export function subRoadmap(r: RoadmapView, moduleIds: string[]): RoadmapView {
  const keep = new Set(moduleIds);
  const concepts = r.concepts.filter((c) => keep.has(c.module_id));
  const slugs = new Set(concepts.map((c) => c.slug));
  return { ...r, modules: r.modules.filter((m) => keep.has(m.id)), concepts, edges: r.edges.filter((e) => slugs.has(e.source) && slugs.has(e.target)), study_order: r.study_order.filter((s) => slugs.has(s)) };
}

/** A roadmap reduced to the named concepts (and the edges between them), for a small, readable picture on a phone. */
export function pickRoadmap(r: RoadmapView, slugs: string[]): RoadmapView {
  const keep = new Set(slugs);
  const concepts = r.concepts.filter((c) => keep.has(c.slug));
  const modules = new Set(concepts.map((c) => c.module_id));
  return { ...r, modules: r.modules.filter((m) => modules.has(m.id)), concepts, edges: r.edges.filter((e) => keep.has(e.source) && keep.has(e.target)), study_order: r.study_order.filter((s) => keep.has(s)) };
}

/** What the hero frame shows. Only the featured module is drawn, so the lit chain ends inside the frame and the view can fit the whole lane
 * (title, every node and every label). A phone gets the first two columns only (Tokens -> Transformer), so labels stay readable. */
export function heroPicture(phone: boolean): { roadmap: RoadmapView; highlight: string; fit: string[]; caption: string } {
  const featured = featuredModule();
  const roadmap = phone
    ? pickRoadmap(sampleRoadmap, ["nlp-llm-foundations.text-preprocessing", "nlp-llm-foundations.word-embeddings", HERO_CONCEPT])
    : subRoadmap(sampleRoadmap, [featured.id]);
  const title = sampleRoadmap.concepts.find((c) => c.slug === HERO_CONCEPT)?.title ?? "";
  return { roadmap, highlight: HERO_CONCEPT, fit: [`lane-${featured.id}`], caption: `The real sample roadmap, ${phone ? "part of " : ""}one module. ${title} is selected, so everything it builds on stays lit.` };
}

export type SegmentStats = { concepts: number; videos: number; segmentMinutes: number; videoMinutes: number; percent: number };

/** Seconds covered by some time ranges: a stretch shared by two concepts counts once. */
function coveredSeconds(ranges: [number, number][]): number {
  let total = 0, end = 0;
  for (const [start, stop] of [...ranges].sort((a, b) => a[0] - b[0])) {
    total += Math.max(0, stop - Math.max(start, end));
    end = Math.max(end, stop);
  }
  return total;
}

/** Minutes of video the sample roadmap shows (every segment, shared stretches once) against the full length of the videos they come from.
 * The same definition as the evaluation figures in the README. */
export function segmentStats(steps: PathStep[]): SegmentStats {
  const videos = new Map<string, number>();
  const ranges = new Map<string, [number, number][]>();
  let concepts = 0;
  for (const s of steps) {
    for (const [id, v] of Object.entries(s.videos)) videos.set(id, v.duration_s ?? 0);
    if (s.segments.length > 0) concepts += 1;
    for (const g of s.segments) ranges.set(g.youtube_id, [...(ranges.get(g.youtube_id) ?? []), [g.start_s, g.end_s]]);
  }
  const segment = [...ranges.values()].reduce((sum, r) => sum + coveredSeconds(r), 0);
  const full = [...ranges.keys()].reduce((sum, id) => sum + (videos.get(id) ?? 0), 0);
  return { concepts, videos: ranges.size, segmentMinutes: Math.round(segment / 60), videoMinutes: Math.round(full / 60), percent: full > 0 ? Math.round((segment / full) * 100) : 0 };
}

export function hoursMinutes(minutes: number): string {
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return h > 0 ? `${h} h ${m} min` : `${m} min`;
}

/** The sample's prerequisite links, and how many have their first concept later than their second in the study order. */
export function orderCheck(r: RoadmapView = sampleRoadmap): { links: number; broken: number } {
  const at = new Map(r.study_order.map((slug, i) => [slug, i]));
  const links = r.edges.filter((e) => e.kind === "prerequisite");
  return { links: links.length, broken: links.filter((e) => !((at.get(e.source) ?? Infinity) < (at.get(e.target) ?? -1))).length };
}

/** Measured figures that are not derived from the sample file; each says where it comes from. */
export const MEASURED = {
  agents: { value: 8, source: "Counted in the project's code: profiler, market analyst, curriculum architect, channel scout, segment judge, educator, gap filler and reviewer." },
  repeatCredits: { value: 0, source: "A live rebuild of one module's path on 20 December 2026 used 0 transcript credits and 1 low-cost model call." },
} as const;

