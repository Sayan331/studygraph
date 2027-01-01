import { describe, expect, it } from "vitest";
import roadmapJson from "../../lib/sample/roadmap.json";
import pathJson from "../../lib/sample/path.json";
import { pathView, roadmapView } from "@/lib/schemas";

describe("real API data", () => {
  it("parses the sample roadmap", () => {
    const r = roadmapView.parse(roadmapJson);
    expect(r.concepts).toHaveLength(26);
    expect(r.modules).toHaveLength(6);
  });
  it("keeps the local study order and concept names without video data", () => {
    const r = roadmapView.parse(roadmapJson);
    const p = pathView.parse(pathJson);
    expect(p.roadmap_id).toBe(r.id);
    expect(p.steps.map((s) => s.concept_slug)).toEqual(r.study_order);
    for (const step of p.steps) {
      expect(step.concept_title).toBe(r.concepts.find((c) => c.slug === step.concept_slug)?.title);
      expect(step).toMatchObject({ segments: [], videos: {}, watch_minutes: 0, time_note: "", time_label: "" });
    }
    expect(JSON.stringify(pathJson)).not.toMatch(/youtube|channel_title|duration_s|vetoed_segments/i);
  });
});
