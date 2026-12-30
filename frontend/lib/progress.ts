import type { ProgressSummary, RoadmapView } from "./schemas";

export function percentOf(done: number, total: number): number {
  if (total <= 0) return 0;
  return Math.min(100, Math.floor((Math.max(0, done) * 100) / total));
}

export const doneIdSet = (progress: Pick<ProgressSummary, "done_concept_ids">): Set<string> => new Set(progress.done_concept_ids);

export function withDone(roadmap: RoadmapView, conceptId: string, done: boolean): RoadmapView {
  const ids = doneIdSet(roadmap.progress);
  if (done) ids.add(conceptId); else ids.delete(conceptId);
  const total = roadmap.concepts.length;
  return { ...roadmap, progress: { done: ids.size, total, percent: percentOf(ids.size, total), done_concept_ids: [...ids] } };
}

export function progressLine(p: ProgressSummary): string {
  const base = `${p.done} of ${p.total} concept${p.total === 1 ? "" : "s"} done`;
  return p.done > 0 ? `${base} · ${p.percent}%` : base;
}
