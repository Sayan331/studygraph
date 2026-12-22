/** jobs.test.ts - how job rows become steps, polling pace, and plain-language failure text. */
import { describe, expect, it } from "vitest";
import { failedJobAction, failureHelp, needsNewKey, PLAN_STEPS, PREPARE_STEPS, pollInterval, stepIndex } from "@/lib/jobs";

describe("stepIndex", () => {
  it("follows the stage", () => {
    expect(stepIndex({ status: "running", stage: "market_analyst" }, PLAN_STEPS)).toBe(1);
    expect(stepIndex({ status: "running", stage: "architect" }, PLAN_STEPS)).toBe(2);
  });
  it("starts at the first step for an unknown or missing stage", () => {
    expect(stepIndex({ status: "queued", stage: null }, PLAN_STEPS)).toBe(0);
    expect(stepIndex({ status: "running", stage: "weird" }, PLAN_STEPS)).toBe(0);
  });
  it("is past the last step when done", () => {
    expect(stepIndex({ status: "done", stage: "done" }, PLAN_STEPS)).toBe(PLAN_STEPS.length);
  });
});

describe("pollInterval", () => {
  it("polls fast at first, then every 3 s, and stops when the job ends", () => {
    expect(pollInterval({ status: "running" }, 3)).toBe(1500);
    expect(pollInterval({ status: "running" }, 30)).toBe(3000);
    expect(pollInterval({ status: "done" }, 30)).toBe(false);
    expect(pollInterval({ status: "failed" }, 1)).toBe(false);
    expect(pollInterval(undefined, 1)).toBe(1500);
  });
});

describe("failure text", () => {
  it("explains known kinds and falls back to the server message", () => {
    expect(failureHelp({ error: "x", error_kind: "quota_exhausted" })).toContain("quota");
    expect(failureHelp({ error: "odd failure", error_kind: "weird" })).toBe("odd failure");
    expect(failureHelp({ error: null, error_kind: null })).toBe("Something went wrong.");
  });
  it("sends the learner to Settings only for key problems", () => {
    expect(needsNewKey({ status: "needs_key", error_kind: null })).toBe(true);
    expect(needsNewKey({ status: "failed", error_kind: "auth" })).toBe(true);
    expect(needsNewKey({ status: "failed", error_kind: "timeout" })).toBe(false);
  });
});

describe("after a failed job", () => {
  it("retries only planning; other jobs are started again by their own screen, never retried", () => {
    expect(failedJobAction("generate", false)).toBe("retry");
    for (const kind of ["run_roadmap", "resolve_module", "regenerate_node", "build_path", "fill_gaps"]) {
      expect(failedJobAction(kind, true)).toBe("again");
      expect(failedJobAction(kind, false)).toBe("none");
    }
  });
});

describe("prepare steps", () => {
  it("follow the orchestrator's stage text", () => {
    expect(stepIndex({ status: "running", stage: "starting" }, PREPARE_STEPS)).toBe(0);
    expect(stepIndex({ status: "running", stage: "module 1/1: resolving" }, PREPARE_STEPS)).toBe(0);
    expect(stepIndex({ status: "running", stage: "module 1/1: filling gaps" }, PREPARE_STEPS)).toBe(1);
    expect(stepIndex({ status: "running", stage: "module 1/1: building path" }, PREPARE_STEPS)).toBe(2);
    expect(stepIndex({ status: "done", stage: "done" }, PREPARE_STEPS)).toBe(3);
  });
});
