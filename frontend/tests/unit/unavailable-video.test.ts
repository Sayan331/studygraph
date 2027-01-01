import { createElement } from "react";
// @ts-expect-error
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Resources } from "@/components/Resources";
import { pathStep, type PathStep } from "@/lib/schemas";

const raw = {
  position: 1, concept_id: "c", concept_slug: "c", concept_title: "C", module_id: "m", level: "core", est_minutes: null, gap: true, built: true,
  why_next: "", watch_minutes: 0, time_note: "", segments: [], fallback: [], videos: {},
};

const shown = (step: PathStep) => renderToStaticMarkup(createElement(Resources, { step }));

describe("a video that YouTube no longer has", () => {
  it("is named as no longer available, not as never prepared", () => {
    const html = shown(pathStep.parse({ ...raw, unavailable_videos: 1 }));
    expect(html).toContain("Video no longer available");
    expect(html).not.toContain("Nothing prepared");
  });

  it("is not mentioned on other steps, or when an older server says nothing about it", () => {
    const html = shown(pathStep.parse(raw));
    expect(html).not.toContain("no longer available");
    expect(html).toContain("Nothing prepared");
  });
});
