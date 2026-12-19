/** my-roadmaps.test.ts - the words and dates on the "My roadmaps" cards (pure functions). */
import { describe, expect, it } from "vitest";
import { createdLabel, modulesLine, statusInfo } from "@/lib/myRoadmaps";

describe("statusInfo", () => {
  it("turns every server status into plain words and a tone", () => {
    expect(statusInfo("ready")).toEqual({ label: "Ready", tone: "ok" });
    expect(statusInfo("planning").label).toBe("Planning…");
    expect(statusInfo("resolving").label).toBe("Finding videos…");
    expect(statusInfo("failed")).toEqual({ label: "Needs attention", tone: "bad" });
    expect(statusInfo("draft").label).toBe("Draft");
  });
  it("never shows a raw status it does not know", () => {
    expect(statusInfo("something_new")).toEqual({ label: "Unknown", tone: "neutral" });
  });
});

describe("modulesLine", () => {
  it("counts prepared modules", () => {
    expect(modulesLine(2, 7)).toBe("2 of 7 modules prepared");
    expect(modulesLine(1, 1)).toBe("1 of 1 module prepared");
    expect(modulesLine(0, 0)).toBe("No modules yet");
  });
});

describe("createdLabel", () => {
  it("shows a readable date", () => {
    expect(createdLabel("2026-12-19T09:00:00Z")).toMatch(/19 Dec 2026|20 Dec 2026/);       // depends on the viewer's time zone
  });
  it("falls back to an empty string for a bad date instead of showing 'Invalid Date'", () => {
    expect(createdLabel("not a date")).toBe("");
  });
});
