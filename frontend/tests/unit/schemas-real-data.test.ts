/** schemas-real-data.test.ts - the zod schemas accept the real sample roadmap and path exported from the live API. */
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
  it("parses the sample path with video and article steps", () => {
    const p = pathView.parse(pathJson);
    expect(p.steps).toHaveLength(26);
    expect(new Set(p.steps.flatMap((s) => s.fallback.map((f) => f.kind)))).toEqual(new Set(["article"]));
    expect(p.steps.some((s) => s.segments.length > 0)).toBe(true);
  });
});

describe("fixture freshness (22 Dec 2026 sample)", () => {
  it("text cleaning and tokenization has Karpathy's tokenizer video as primary, as the live path does", () => {
    const step = pathView.parse(pathJson).steps.find((s) => s.concept_slug === "nlp-llm-foundations.text-preprocessing")!;
    const primary = step.segments.find((s) => s.role === "primary")!;
    expect(step.concept_title).toBe("Text Cleaning and Tokenization Basics");
    expect(step.videos[primary.youtube_id]?.channel_title).toBe("Andrej Karpathy");
  });
});
