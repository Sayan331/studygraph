/** schemas-real-data.test.ts - the zod schemas accept the real sample roadmap and path exported from the live API. */
import { describe, expect, it } from "vitest";
import roadmapJson from "../../lib/sample/roadmap.json";
import pathJson from "../../lib/sample/path.json";
import { pathView, roadmapView } from "@/lib/schemas";

describe("real API data", () => {
  it("parses the sample roadmap", () => {
    const r = roadmapView.parse(roadmapJson);
    expect(r.concepts).toHaveLength(31);
    expect(r.modules).toHaveLength(7);
  });
  it("parses the sample path with video, article and note steps", () => {
    const p = pathView.parse(pathJson);
    expect(p.steps).toHaveLength(31);
    expect(new Set(p.steps.flatMap((s) => s.fallback.map((f) => f.kind)))).toEqual(new Set(["article", "note"]));
    expect(p.steps.some((s) => s.segments.length > 0)).toBe(true);
  });
});

describe("fixture freshness (20 Dec 2026 refresh)", () => {
  it("Tokens has Karpathy's tokenizer video as primary, as the live path does after the tie-rule fix", () => {
    const step = pathView.parse(pathJson).steps[0]!;
    const primary = step.segments.find((s) => s.role === "primary")!;
    expect(step.concept_title).toBe("Tokens and Subword Tokenization");
    expect(step.videos[primary.youtube_id]?.channel_title).toBe("Andrej Karpathy");
  });
});
