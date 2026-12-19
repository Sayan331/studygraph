/**
 * progress.ts - the pure logic behind progress ticks: the percentage, the optimistic update, the plain-words summary line.
 * Why: the server is the source of truth, but the screen updates the moment you tick (before the save finishes). `withDone` is that instant
 * update; `percentOf` is the same rounded-down rule as the backend's `percent_of`, so the number does not jump when the server answers.
 */
import type { ProgressSummary, RoadmapView } from "./schemas";

/** Whole percent done, rounded down (never 100% until everything is done); 0 for an empty roadmap. */
export function percentOf(done: number, total: number): number {
  if (total <= 0) return 0;
  return Math.min(100, Math.floor((Math.max(0, done) * 100) / total));
}

export const doneIdSet = (progress: Pick<ProgressSummary, "done_concept_ids">): Set<string> => new Set(progress.done_concept_ids);

/** A copy of the roadmap with one concept ticked or unticked and the counts recomputed. The input is not changed. */
export function withDone(roadmap: RoadmapView, conceptId: string, done: boolean): RoadmapView {
  const ids = doneIdSet(roadmap.progress);
  if (done) ids.add(conceptId); else ids.delete(conceptId);
  const total = roadmap.concepts.length;
  return { ...roadmap, progress: { done: ids.size, total, percent: percentOf(ids.size, total), done_concept_ids: [...ids] } };
}

/** "3 of 31 concepts done · 9%" (the percentage appears once something is done). */
export function progressLine(p: ProgressSummary): string {
  const base = `${p.done} of ${p.total} concept${p.total === 1 ? "" : "s"} done`;
  return p.done > 0 ? `${base} · ${p.percent}%` : base;
}
