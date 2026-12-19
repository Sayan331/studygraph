/** modules.test.ts - prepared vs waiting modules, on the real sample and on a roadmap with only two modules built. */
import { describe, expect, it } from "vitest";
import roadmapJson from "../../lib/sample/roadmap.json";
import pathJson from "../../lib/sample/path.json";
import { moduleStates } from "@/lib/modules";
import { pathView, roadmapView } from "@/lib/schemas";

const roadmap = roadmapView.parse(roadmapJson);
const path = pathView.parse(pathJson);

describe("moduleStates", () => {
  it("marks every module of the finished sample as prepared", () => {
    const states = moduleStates(roadmap, path.steps);
    expect(states).toHaveLength(7);
    expect(states.every((m) => m.prepared)).toBe(true);
  });
  it("marks modules without built steps as waiting", () => {
    const firstTwo = new Set(roadmap.modules.slice().sort((a, b) => a.position - b.position).slice(0, 2).map((m) => m.id));
    const states = moduleStates(roadmap, path.steps.filter((s) => firstTwo.has(s.module_id)));
    expect(states.map((m) => m.prepared)).toEqual([true, true, false, false, false, false, false]);
    expect(states[2]!.built).toBe(0);
  });
  it("does not count unbuilt steps", () => {
    const steps = path.steps.map((s) => ({ ...s, built: false }));
    expect(moduleStates(roadmap, steps).some((m) => m.prepared)).toBe(false);
  });
});
