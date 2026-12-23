/**
 * latest-job.test.ts - the words for a job found again later, and which jobs the site-wide banner announces.
 */
import { describe, expect, it } from "vitest";
import { announcedJobs, jobLine, jobName } from "@/lib/jobs";
import { roadmapList, type RoadmapListItem } from "@/lib/schemas";

const NOW = Date.parse("2026-12-23T12:00:00Z");
const item = (id: string, status: string | null, updated = "2026-12-23T11:00:00Z"): RoadmapListItem => roadmapList.parse({
  roadmaps: [{ id, title: id, topics: [id], status: "ready", created_at: updated, modules: 1, prepared_modules: 0, concepts: 1, done: 0, percent: 0,
    latest_job: status === null ? null : { id: `job-${id}`, kind: "run_roadmap", status, updated_at: updated } }],
}).roadmaps[0]!;

describe("job words", () => {
  it("says the step of a running job and the button of a stopped one", () => {
    expect(jobLine({ kind: "generate", status: "running", stage: "architect" })).toBe("Planning, step 3 of 4");
    expect(jobLine({ kind: "run_roadmap", status: "running", stage: "module 1/1: filling gaps" })).toBe("Preparing a module, step 2 of 3");
    expect(jobLine({ kind: "regenerate_node", status: "queued", stage: null })).toBe("Looking for a video");
    expect(jobLine({ kind: "generate", status: "failed", stage: null })).toBe("Stopped: Retry");
    expect(jobLine({ kind: "run_roadmap", status: "needs_key", stage: null })).toBe("Stopped: Prepare again");
  });
  it("names the module when it is known", () => {
    expect(jobName("run_roadmap", "Basics")).toBe('Preparing "Basics"');
    expect(jobName("generate")).toBe("Planning your roadmap");
  });
});

describe("announcedJobs", () => {
  const list = [item("stopped", "failed"), item("done", "done"), item("running", "running"), item("old", "failed", "2026-12-01T00:00:00Z"), item("none", null)];
  it("lists running work first, then recently stopped work", () => {
    expect(announcedJobs(list, NOW, []).map((r) => r.id)).toEqual(["running", "stopped"]);
  });
  it("leaves out a dismissed job, but never a running one", () => {
    expect(announcedJobs(list, NOW, ["job-stopped", "job-running"]).map((r) => r.id)).toEqual(["running"]);
  });
  it("reads an older server's list, which has no jobs", () => {
    const old = roadmapList.parse({ roadmaps: [{ id: "a", title: "a", topics: [], status: "ready", created_at: "x", modules: 0, prepared_modules: 0, concepts: 0, done: 0, percent: 0 }] });
    expect(announcedJobs(old.roadmaps, NOW, [])).toEqual([]);
  });
});
