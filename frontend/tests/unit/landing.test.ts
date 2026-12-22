/** landing.test.ts - the landing page's numbers come from the real sample, and the module sub-graph keeps only what belongs to it. */
import { describe, expect, it } from "vitest";
import { chainOf } from "@/lib/graphModel";
import { featuredModule, featuredSlugs, HERO_CONCEPT, hoursMinutes, orderCheck, sampleRoadmap, samplePath, segmentStats, subRoadmap } from "@/lib/landing";

describe("landing numbers", () => {
  it("derives the segment-versus-video figures from the sample and they are sane", () => {
    const s = segmentStats(samplePath.steps);
    expect(s.concepts).toBe(19);                                         // "19 with video" in the sample's summary
    expect([s.videos, s.segmentMinutes, s.videoMinutes, s.percent]).toEqual([10, 81, 657, 12]);   // the figures the README gives
    expect(s.segmentMinutes).toBeGreaterThan(0);
    expect(s.segmentMinutes).toBeLessThan(s.videoMinutes);
    expect(s.percent).toBeGreaterThan(0);
    expect(s.percent).toBeLessThan(100);
  });
  it("checks every prerequisite link against the study order, and notices a wrong one", () => {
    expect(orderCheck()).toEqual({ links: 31, broken: 0 });
    expect(orderCheck({ ...sampleRoadmap, study_order: [...sampleRoadmap.study_order].reverse() }).broken).toBe(31);
  });
  it("formats minutes", () => {
    expect(hoursMinutes(37)).toBe("37 min");
    expect(hoursMinutes(348)).toBe("5 h 48 min");
  });
});

describe("hero concept and sub-roadmap", () => {
  it("the hero concept is in the featured module (the picture is zoomed there) and its chain is lit inside it", () => {
    const shown = featuredSlugs();
    expect(shown).toHaveLength(5);
    expect(shown).toContain(HERO_CONCEPT);
    const lit = [...chainOf(sampleRoadmap, HERO_CONCEPT)].filter((s) => shown.includes(s));
    expect(lit.length).toBeGreaterThanOrEqual(3);                        // embeddings -> transformer -> context windows
  });
  it("subRoadmap keeps only the chosen modules' concepts and the edges inside them", () => {
    const featured = featuredModule();
    const sub = subRoadmap(sampleRoadmap, [featured.id]);
    expect(sub.modules).toHaveLength(1);
    expect(sub.concepts.every((c) => c.module_id === featured.id)).toBe(true);
    const slugs = new Set(sub.concepts.map((c) => c.slug));
    expect(sub.edges.every((e) => slugs.has(e.source) && slugs.has(e.target))).toBe(true);
    expect(sub.study_order.every((s) => slugs.has(s))).toBe(true);
  });
});
