/** The words on the project screens: the label under an answer, the sentence for a missing reason, which links are clickable, what is sent. */
import { describe, expect, it } from "vitest";
import { isWorking, labelText, missingReason, moreCost, nothingNewTitles, projectStep, safeLink, sentNotice, splitBlanks } from "@/lib/projects";
import { projectView } from "@/lib/schemas";
import fixture from "../fixtures/project-view.json";

describe("projects", () => {
  it("names the label by where the answer comes from", () => {
    expect(labelText("repo_says", "repo")).toBe("Your repo says why");
    expect(labelText("repo_says", "description")).toBe("You said why");
    expect(labelText("seen_in_code", "repo")).toBe("Seen in the code");
    expect(labelText("no_reason", "repo")).toBe("No reason found");
    expect(labelText(null, "repo")).toBeNull();
  });
  it("says no reason was found only on a why question without one", () => {
    expect(missingReason("seen_in_code", "decisions", "repo")).toBe("No reason was found in the files I read.");
    expect(missingReason("no_reason", "alternatives", "description")).toBe("You did not say why in your answers.");
    expect(missingReason("repo_says", "decisions", "repo")).toBeNull();
    expect(missingReason("seen_in_code", "theory", "repo")).toBeNull();
  });
  it("makes only GitHub links clickable", () => {
    expect(safeLink("https://github.com/a/b/blob/abc/x.py#L1-L2")).not.toBeNull();
    for (const url of [null, "javascript:alert(1)", "http://github.com/a", "https://github.com.evil.test/a", "https://evil.test"]) expect(safeLink(url)).toBeNull();
  });
  it("says the cost and what leaves the machine before anything starts", () => {
    expect(moreCost({ kind: "repo", more_calls: 1, more_github_requests: 5 })).toBe("This makes 1 model call with your key and reads 5 files from GitHub again, as they were the first time.");
    expect(moreCost({ kind: "description", more_calls: 1, more_github_requests: 0 })).toBe("This makes 1 model call with your key.");
    expect(sentNotice("repo", "gemini").join(" ")).toMatch(/Google may use and read it/);
    expect(sentNotice("description", "anthropic").join(" ")).not.toMatch(/Google|GitHub/);
    expect(sentNotice("description", "anthropic").join(" ")).toMatch(/sent to Anthropic with your key/);
    expect(sentNotice("repo", "openai").join(" ")).toMatch(/sent to OpenAI with your key/);
  });
  it("knows when a job is still working and which step it is on", () => {
    expect(isWorking({ job: null })).toBe(false);
    expect(isWorking({ job: { id: "j", status: "running", stage: "writing", error: null, nothing_new: [] } })).toBe(true);
    expect([projectStep("starting"), projectStep("reading"), projectStep("writing")]).toEqual([0, 0, 2]);
  });
});

describe("the server's answer", () => {
  it("has the shape the screen expects", () => {
    const view = projectView.parse(fixture);
    expect(view.chains.map((c) => c.questions.length)).toEqual([5, 5, 5, 5, 5, 5]);
    expect(view.complete).toBe(true);
  });
});

describe("blanks and repeats", () => {
  it("cuts an answer at its blanks so they can be marked", () => {
    const parts = splitBlanks("I kept a list. [Your reason: why a list?] It is read once.");
    expect(parts.map((p) => p.blank)).toEqual([false, true, false]);
    expect(parts.map((p) => p.text).join("")).toBe("I kept a list. [Your reason: why a list?] It is read once.");
    expect(splitBlanks("See rows[0] in the file.").every((p) => !p.blank)).toBe(true);
  });

  it("names the chains a finished job got nothing new for", () => {
    const chains = projectView.parse(fixture).chains;
    const job = { id: "j", status: "done" as const, stage: "done", error: null, nothing_new: [chains[2]!.id] };
    expect(nothingNewTitles({ job, chains })).toEqual([chains[2]!.title]);
    expect(nothingNewTitles({ job: { ...job, status: "failed" }, chains })).toEqual([]);
    expect(nothingNewTitles({ job: null, chains })).toEqual([]);
  });
});
