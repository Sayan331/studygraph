/** landing.test.ts - the landing page's numbers come from the real sample, and the module sub-graph keeps only what belongs to it. */
import { describe, expect, it } from "vitest";
import { chainOf } from "@/lib/graphModel";
import { HERO_CONCEPT, hoursMinutes, sampleRoadmap, samplePath, segmentStats, subRoadmap } from "@/lib/landing";

describe("landing numbers", () => {
  it("derives the segment-versus-video figures from the sample and they are sane", () => {
    const s = segmentStats(samplePath.steps);
    expect(s.concepts).toBe(10);                                         // "10 with video" in the sample's summary
    expect(s.segmentMinutes).toBeGreaterThan(0);
    expect(s.segmentMinutes).toBeLessThan(s.videoMinutes);
    expect(s.percent).toBeGreaterThan(0);
    expect(s.percent).toBeLessThan(100);
  });
  it("formats minutes", () => {
    expect(hoursMinutes(37)).toBe("37 min");
    expect(hoursMinutes(348)).toBe("5 h 48 min");
  });
});

describe("hero concept and sub-roadmap", () => {
  it("the hero concept exists and its chain crosses several modules", () => {
    const c = sampleRoadmap.concepts.find((x) => x.slug === HERO_CONCEPT);
    expect(c).toBeDefined();
    const modules = new Set([...chainOf(sampleRoadmap, HERO_CONCEPT)].map((s) => sampleRoadmap.concepts.find((x) => x.slug === s)?.module_id));
    expect(modules.size).toBeGreaterThanOrEqual(3);
  });
  it("subRoadmap keeps only the chosen modules' concepts and the edges inside them", () => {
    const first = sampleRoadmap.modules.slice().sort((a, b) => a.position - b.position)[0]!;
    const sub = subRoadmap(sampleRoadmap, [first.id]);
    expect(sub.modules).toHaveLength(1);
    expect(sub.concepts.every((c) => c.module_id === first.id)).toBe(true);
    const slugs = new Set(sub.concepts.map((c) => c.slug));
    expect(sub.edges.every((e) => slugs.has(e.source) && slugs.has(e.target))).toBe(true);
    expect(sub.study_order.every((s) => slugs.has(s))).toBe(true);
  });
});
