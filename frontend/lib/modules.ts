/**
 * modules.ts - which modules of a roadmap are prepared (every concept has a built path step) and which still wait for the learner.
 * Why: after the first two modules the run job stops (lazy resolution); the learner prepares the others on demand, so the screens must
 * know the difference. Pure functions, unit-tested.
 */
import type { PathStep, RoadmapView } from "./schemas";

export type ModuleState = { moduleId: string; title: string; position: number; concepts: number; built: number; prepared: boolean };

export function moduleStates(roadmap: Pick<RoadmapView, "modules" | "concepts">, steps: Pick<PathStep, "module_id" | "built">[]): ModuleState[] {
  return [...roadmap.modules].sort((a, b) => a.position - b.position).map((m) => {
    const concepts = roadmap.concepts.filter((c) => c.module_id === m.id).length;
    const built = steps.filter((s) => s.module_id === m.id && s.built).length;
    return { moduleId: m.id, title: m.title, position: m.position, concepts, built, prepared: concepts > 0 && built >= concepts };
  });
}
