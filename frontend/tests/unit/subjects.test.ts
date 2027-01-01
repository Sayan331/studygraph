import { describe, expect, it } from "vitest";
import fixture from "../fixtures/subjects.json";
import { jobLine, jobName, stepsFor } from "@/lib/jobs";
import {
  buildLine, callsLine, chosenRows, day, EMPTY_SUBJECT_FORM, foundSubjects, hoursLine, leftOutLines, noteLine, personalLine, preparedFor,
  reasonLine, splitList, stagesOf, subjectBuilt, subjectFormErrors, subjectPlan, toPlanForm, toRow, topicNote, totalLine, nothingFoundLine } from "@/lib/subjects";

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
  it("builds every subject of a complete roadmap, or the ticked ones", () => {
    const ticked = rows.map((r) => ({ ...r, ticked: r.name === "Python" || r.name === "Alpha" }));
    expect(chosenRows(rows, null)).toHaveLength(0);
    expect(chosenRows(rows, "complete")).toHaveLength(6);
    expect(chosenRows(ticked, "some").map((r) => r.name).sort()).toEqual(["Alpha", "Python"]);
    expect(totalLine([], found)).toBe("");
    expect(totalLine([row("Python")], found)).toBe("1 subject. About 10 model calls, 1 on the slower model.");
    expect(totalLine(chosenRows(ticked, "some"), found)).toBe("2 subjects, each a stage of one roadmap. 1 prepared and ready at once. About 12 model calls, 1 on the slower model, one subject after another.");
    expect(totalLine([row("Alpha"), row("Alpha")], { ...found, personal: false })).toBe("2 subjects, each a stage of one roadmap. 2 prepared and ready at once. No model calls.");
  });
  it("says prepared and the calls from the server's numbers", () => {
    expect(preparedFor(row("Alpha"))?.version).toBe(2);
    expect(preparedFor(row("Alphy"))).toBeNull();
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
  const plan = subjectPlan.parse(fixture.plan);
  const paused = subjectPlan.parse(fixture.plan_paused);
  const queued = subjectPlan.parse(fixture.plan_queued);
  it("reads an overlap and names the earlier subject when available", () => {
    const note = topicNote.parse({ kind: "overlap", reason_from: "overlap", quote: "Table indexes", project: "Databases" });
    expect(note.kind).toBe("overlap");
    expect(noteLine(note)).toBe("Also covered in Databases: Table indexes");
    expect(noteLine({ ...note, project: "" })).toBe("Also covered in an earlier subject: Table indexes");
  });
  it("reads the server's plan and says why topics are there", () => {
    expect(subjectBuilt.parse(fixture.built).stages).toBe(3);
    expect(personalLine(plan.personal)).toBe("For your job and projects: 1 topic moved earlier, 1 topic added.");
    expect(plan.notes[fixture.ids.raised]!.map(noteLine)).toEqual(["You said you know this", "Raised for you: “REST APIs in Python”"]);
    expect(noteLine(plan.notes[fixture.ids.extra]![0]!)).toBe("Added for you: “relational databases”");
    expect(stagesOf(plan).map((s) => [s.title, s.state])).toEqual([["Zeta Alpha", "ready"], ["Python", "ready"], ["Databases", "ready"]]);
    expect(stagesOf(plan)[2]!.shared.length).toBeGreaterThan(0);
  });
  it("says where the build is, and why it stopped", () => {
    expect(buildLine(queued)).toBe("1 of 3 subjects ready. You can close this page and come back.");
    expect(buildLine(paused)).toContain("2 of 3 subjects ready. The stronger model's daily limit is used up.");
    expect(buildLine(plan)).toBe("");
    expect(buildLine({ ...paused, pause: "stopped" })).toContain("Stopped. What is ready stays");
    expect(buildLine({ ...paused, pause: "" })).toBe("2 of 3 subjects ready. Press Continue to plan the rest.");
  });
  it("compares the planned hours with the learner's date only when there is one", () => {
    expect(hoursLine({ hours_planned: 30, hours_available: null })).toBe("");
    expect(hoursLine({ hours_planned: 30, hours_available: 60 })).toBe("Planned: about 30 h. You have about 60 h until your date.");
    expect(hoursLine(plan)).toContain("Start with the must-know topics.");
  });
  it("names the waiting, failed and empty states", () => {
    expect(personalLine(subjectPlan.parse(fixture.plan_failed).personal)).toBe("Personal part not added yet.");
    expect(personalLine({ ...plan.personal, state: "pending" })).toContain("Adding the part");
    expect(personalLine({ ...plan.personal, raised: 0, added: 0 })).toBe("Nothing needed changing for your job and projects.");
    expect(personalLine({ ...plan.personal, state: "none" })).toBe("");
  });
  it("has its own job words", () => {
    expect(jobName("build_stages")).toBe("Planning your subjects");
    expect(jobName("write_notes")).toBe("Writing notes");
    expect(jobLine({ kind: "build_stages", status: "failed", stage: null })).toBe("Stopped: Continue");
    expect(jobLine({ kind: "build_stages", status: "running", stage: "planning Databases" })).toBe("Planning your subjects, step 4 of 5");
    expect(jobLine({ kind: "write_notes", status: "running", stage: null })).toBe("Writing notes");
    expect(stepsFor("build_stages")).toHaveLength(5);
  });
});

describe("nothing found", () => {
  it("says so plainly and points at adding by hand", () => {
    expect(nothingFoundLine(false)).toContain("We found no subject in what you wrote. Add the subjects you want yourself below");
    expect(nothingFoundLine(true)).toContain("no other subject");
  });
});
