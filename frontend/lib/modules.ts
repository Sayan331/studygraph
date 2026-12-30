import type { PathStep, RoadmapView } from "./schemas";

export type ModuleState = { moduleId: string; title: string; position: number; concepts: number; built: number; prepared: boolean };

export function moduleStates(roadmap: Pick<RoadmapView, "modules" | "concepts">, steps: Pick<PathStep, "module_id" | "built">[]): ModuleState[] {
  return [...roadmap.modules].sort((a, b) => a.position - b.position).map((m) => {
    const concepts = roadmap.concepts.filter((c) => c.module_id === m.id).length;
    const built = steps.filter((s) => s.module_id === m.id && s.built).length;
    return { moduleId: m.id, title: m.title, position: m.position, concepts, built, prepared: concepts > 0 && built >= concepts };
  });
}
