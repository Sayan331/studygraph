/** subjects.test.ts - the subject form's checks and words, and that what the server answers (the fixture) is read without loss. */
import { describe, expect, it } from "vitest";
import fixture from "../fixtures/subjects.json";
import { jobLine, jobName, stepsFor } from "@/lib/jobs";
import {
  buildNow, callsLine, chosenRows, countLine, day, EMPTY_SUBJECT_FORM, foundSubjects, leftOutLines, noteLine, personalLine, planAnswer, preparedFor,
  reasonLine, splitList, subjectBuilt, subjectFormErrors, toPlanForm, toRow,
} from "@/lib/subjects";

const TODAY = "2026-12-28";
const found = foundSubjects.parse(fixture.found);
const rows = found.subjects.map(toRow);
const row = (name: string) => rows.find((r) => r.name === name)!;

describe("the form", () => {
  it("refuses an empty form, and accepts any one thing to go on", () => {
    expect(subjectFormErrors(EMPTY_SUBJECT_FORM, TODAY).nothing).toContain("Tell us something");
    expect(subjectFormErrors({ ...EMPTY_SUBJECT_FORM, inWords: "   ", known: "Indexes" }, TODAY).nothing).toBeDefined();
    for (const patch of [{ inWords: "a job" }, { targetRole: "SDE" }, { wanted: "SQL" }, { jobDescription: "Python" }, { projectIds: ["p"] }])
      expect(subjectFormErrors({ ...EMPTY_SUBJECT_FORM, ...patch }, TODAY)).toEqual({});
  });
  it("checks hours, the date and the list sizes", () => {
    const bad = { ...EMPTY_SUBJECT_FORM, wanted: Array.from({ length: 13 }, (_, i) => `S${i}`).join(","), weeklyHours: "0", date: TODAY };
    expect(Object.keys(subjectFormErrors(bad, TODAY)).sort()).toEqual(["date", "wanted", "weeklyHours"]);
  });
  it("sends lists, numbers and an empty date as the server expects", () => {
    const sent = toPlanForm({ ...EMPTY_SUBJECT_FORM, wanted: "SQL, , Operating Systems\n", weeklyHours: "6" });
    expect(sent).toMatchObject({ wanted: ["SQL", "Operating Systems"], weekly_hours: 6, deadline: null, project_ids: [] });
    expect(splitList(" a ,b")).toEqual(["a", "b"]);
  });
});

describe("the choice", () => {
  it("gives every subject its reason in the learner's own words", () => {
    expect(reasonLine(row("Python"))).toBe("From the job description: “REST APIs in Python”");
    expect(reasonLine(row("Databases"))).toBe("You asked for it");
    expect(reasonLine({ reason_from: "project", quote: "a queue", project: "notes", usual_for: "" })).toBe("From your project notes: “a queue”");
  });
  it("says usual for a role, never as a quote, and lists those after the quoted ones", () => {
    expect(reasonLine(row("System Design"))).toBe("Usual for: backend engineer");
    expect(rows.at(-1)!.name).toBe("System Design");
    const role = foundSubjects.parse(fixture.found_role).subjects;
    expect(role.map(reasonLine)).toEqual(Array(6).fill("Usual for: full stack developer"));
    expect(role.map(reasonLine).join(" ")).not.toContain("“");
  });
  it("builds one: the only ticked one, or the one picked; a complete roadmap starts with the first", () => {
    const ticked = rows.map((r) => ({ ...r, ticked: r.name === "Python" }));
    expect(buildNow(ticked, null, "")).toBeNull();
    expect(buildNow(rows, "some", "")).toBeNull();
    expect(buildNow(ticked, "some", "")?.name).toBe("Python");
    expect(buildNow(rows, "complete", "")?.name).toBe("Databases");
    expect(buildNow(rows, "complete", "Alpha")?.name).toBe("Alpha");
    expect(buildNow(ticked.map((r) => ({ ...r, ticked: r.name !== "Alphy" })), "some", "")).toBeNull();
    expect(chosenRows(rows, "complete")).toHaveLength(6);
    expect(countLine(rows, "complete", row("Python"))).toBe("6 subjects chosen. Building now: Python. The other 5 come later.");
    expect(countLine(ticked, "some", row("Python"))).toBe("1 subject: Python.");
  });
  it("says prepared and the calls from the server's numbers", () => {
    expect(preparedFor(row("Alpha"))?.version).toBe(2);
    expect(preparedFor(row("Alphy"))).toBeNull();                                        // unsure: planned unless chosen
    expect(preparedFor({ ...row("Alphy"), useCore: "ztest-alpha" })?.title).toBe("Zeta Alpha");
    expect(callsLine(row("Python"), found)).toBe("About 10 model calls, 1 on the slower model.");
    expect(callsLine(row("Alpha"), found)).toBe("Prepared, so it is ready at once. Then about 2 model calls to fit it to your job and projects.");
    expect(callsLine(row("Alpha"), { ...found, personal: false })).toBe("Prepared, so it is ready at once: no model calls.");
    expect(day("2026-12-27")).toBe("27 Dec 2026");
  });
  it("says what was removed, and nothing about a suggestion it dropped", () => {
    expect(found.left_out.no_reason).toBe(1);
    expect(leftOutLines(found)).toEqual(["Contact details and links were removed before anything was sent."]);
  });
});

describe("on the roadmap", () => {
  const plan = planAnswer.parse(fixture.plan).plan!;
  it("reads the server's plan and says why topics are there", () => {
    expect(subjectBuilt.parse(fixture.built).prepared).toBe(true);
    expect(personalLine(plan.personal)).toBe("For your job and projects: 1 topic moved earlier, 1 topic added.");
    expect(plan.notes[fixture.ids.raised]!.map(noteLine)).toEqual(["Raised for you: “REST APIs in Python”", "You said you know this"]);
    expect(noteLine(plan.notes[fixture.ids.extra]![0]!)).toBe("Added for you: “relational databases”");
    expect(plan.subjects.filter((s) => s.state === "later").map((s) => s.name)).toEqual(["Python"]);
  });
  it("names the waiting, failed and empty states", () => {
    expect(personalLine(planAnswer.parse(fixture.plan_failed).plan!.personal)).toBe("Personal part not added yet.");
    expect(personalLine({ ...plan.personal, state: "pending" })).toContain("Adding the part");
    expect(personalLine({ ...plan.personal, raised: 0, added: 0 })).toBe("Nothing needed changing for your job and projects.");
    expect(personalLine({ ...plan.personal, state: "none" })).toBe("");
  });
  it("has its own job words", () => {
    expect(jobName("build_stages")).toBe("Adding the part for you");
    expect(jobLine({ kind: "build_stages", status: "failed", stage: null })).toBe("Stopped: Try again");
    expect(jobLine({ kind: "build_stages", status: "running", stage: "writing" })).toBe("Adding the part for you, step 2 of 2");
    expect(stepsFor("build_stages")).toHaveLength(2);
  });
});
