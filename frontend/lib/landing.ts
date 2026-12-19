/**
 * landing.ts - the data behind the landing page, taken from the bundled real sample roadmap (lib/sample/*.json, exported from roadmap
 * b03300fa... on 20 Dec 2026) and from measured figures in our own reports.
 * Why: the owner's rule is "ONLY true, measured figures". Numbers that can be derived from the sample are computed from it here (and unit-tested),
 * so they cannot drift from the data; the rest are constants that each carry the report they come from.
 */
import pathJson from "./sample/path.json";
import roadmapJson from "./sample/roadmap.json";
import { pathView, roadmapView, type PathStep, type RoadmapView } from "./schemas";

export const sampleRoadmap: RoadmapView = roadmapView.parse(roadmapJson);
export const samplePath = pathView.parse(pathJson);

/** The concept lit in the hero picture (zoomed on module 1): its chain runs Tokens -> Transformer -> Decoding and on into later modules. */
export const HERO_CONCEPT = "nlp-foundations.llm-decoding-strategies";

/** Slugs of the first module's concepts: what the hero and the step-2 card fit on screen. */
export function firstModuleSlugs(r: RoadmapView = sampleRoadmap): string[] {
  const first = r.modules.slice().sort((a, b) => a.position - b.position)[0];
  return r.concepts.filter((c) => c.module_id === first?.id).map((c) => c.slug);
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

/** What the hero frame shows. Only module 1 is drawn, so the lit chain ends inside the frame and the view can fit the whole lane
 * (title, every node and every label). A phone gets the first two columns only (Tokens -> Transformer), so labels stay readable. */
export function heroPicture(phone: boolean): { roadmap: RoadmapView; highlight: string; fit: string[]; caption: string } {
  const first = sampleRoadmap.modules.slice().sort((a, b) => a.position - b.position)[0]!;
  const roadmap = phone
    ? pickRoadmap(sampleRoadmap, ["nlp-foundations.tokens-and-tokenization", "nlp-foundations.text-embeddings", "nlp-foundations.transformer-architecture"])
    : subRoadmap(sampleRoadmap, [first.id]);
  const highlight = phone ? "nlp-foundations.transformer-architecture" : HERO_CONCEPT;
  const title = sampleRoadmap.concepts.find((c) => c.slug === highlight)?.title ?? "";
  return { roadmap, highlight, fit: [`lane-${first.id}`], caption: `The real sample roadmap, ${phone ? "start of the " : ""}first module. ${title} is selected, so everything it builds on stays lit.` };
}

export type SegmentStats = { concepts: number; videos: number; segmentMinutes: number; videoMinutes: number; percent: number };

/** Minutes of video the sample roadmap asks you to watch (primary segments) against the full length of the videos they come from. */
export function segmentStats(steps: PathStep[]): SegmentStats {
  const videos = new Map<string, number>();
  let segment = 0, concepts = 0;
  for (const s of steps) {
    for (const [id, v] of Object.entries(s.videos)) videos.set(id, v.duration_s ?? 0);
    const primary = s.segments.filter((g) => g.role === "primary");
    if (primary.length > 0) concepts += 1;
    segment += primary.reduce((sum, g) => sum + (g.end_s - g.start_s), 0);
  }
  const usedVideos = new Set(steps.flatMap((s) => s.segments.filter((g) => g.role === "primary").map((g) => g.youtube_id)));
  const full = [...usedVideos].reduce((sum, id) => sum + (videos.get(id) ?? 0), 0);
  return { concepts, videos: usedVideos.size, segmentMinutes: Math.round(segment / 60), videoMinutes: Math.round(full / 60), percent: full > 0 ? Math.round((segment / full) * 100) : 0 };
}

export function hoursMinutes(minutes: number): string {
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return h > 0 ? `${h} h ${m} min` : `${m} min`;
}

/** Measured figures that are not derived from the sample file; each says where it comes from. */
export const MEASURED = {
  planningSeconds: { value: 91, source: "A live run on 19 December 2026: one request for a RAG roadmap took 91 seconds and used 10 model calls." },
  agents: { value: 8, source: "Counted in the project's code: profiler, market analyst, curriculum architect, channel scout, segment judge, educator, gap filler and reviewer." },
  repeatCredits: { value: 0, source: "A live rebuild of one module's path on 20 December 2026 used 0 transcript credits and 1 low-cost model call." },
} as const;

export const BUGS_LOGGED = 21;      // ``, entries to on 20 Dec 2026; each has symptom, cause, fix and lesson
