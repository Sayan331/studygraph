/** The words on the "My data" page: what is listed as stored, what is called kept, and which roadmaps are protected. */
import { describe, expect, it } from "vitest";
import { deletedLine, KEPT_ALWAYS, KEPT_EVERYTHING, otherTicksLine, protectedNote, storedLines } from "@/lib/myData";
import { myData, type StoredRoadmap } from "@/lib/schemas";

const full: StoredRoadmap = {
  id: "r1", title: "RAG", created_at: "2026-12-20T10:00:00Z", kept: "", modules: 1, concepts: 2, ticks: 1, jobs: 3, study_profile: true, resources: true,
  is_project: false, projects: [],
};
const bare: StoredRoadmap = { ...full, modules: 0, concepts: 0, ticks: 0, jobs: 0, study_profile: false, resources: false };

describe("my data", () => {
  it("lists every kind of thing that is stored, with singular and plural right", () => {
    expect(storedLines(full)).toEqual([
      "Its title, topics and what you typed to make it", "Your study profile for it (level and goal)", "1 module with 2 concepts",
      "Videos and articles chosen for its concepts", "1 tick", "3 job records (what ran, when, and what it used)",
    ]);
  });
  it("lists nothing that is not stored", () => {
    expect(storedLines(bare)).toEqual(["Its title, topics and what you typed to make it"]);
    expect(storedLines({ ...bare, kept: "curated" })).toEqual(["Its title and topics"]);         // imported from a file, not typed
  });
  it("says what stays: the empty rows with dates and counts, and the backups made by hand", () => {
    for (const list of [KEPT_ALWAYS, KEPT_EVERYTHING]) {
      expect(list.join(" ")).toMatch(/Empty rows with their dates and counts/);
      expect(list.join(" ")).toMatch(/backups made by hand/);
    }
    expect(KEPT_EVERYTHING.join(" ")).toMatch(/Public and curated roadmaps/);
  });
  it("lists a project by what is kept of it: quotes, questions and typed reasons, never files", () => {
    const project = { id: "p1", name: "asha/notes", kind: "repo" as const, findings: 3, questions: 30, reasons: 1 };
    expect(storedLines({ ...bare, is_project: true, jobs: 2, projects: [project] })).toEqual([
      "The repository's name and what you typed about your part", "3 short quotes from its files (no file itself is kept)",
      "30 questions with answers", "1 reason you typed", "2 job records (what ran, when, and what it used)",
    ]);
    expect(storedLines({ ...bare, is_project: true, projects: [{ ...project, kind: "description", findings: 1, questions: 0, reasons: 0 }] }))
      .toEqual(["The project's name and your answers about it", "1 short quote from your answers"]);
  });
  it("protects the public and curated roadmaps only", () => {
    expect(protectedNote("")).toBe("");
    expect(protectedNote("curated")).toMatch(/cannot be deleted here, not even by its owner/);
    expect(protectedNote("public")).toMatch(/public sample/);
  });
  it("counts ticks on public roadmaps and roadmaps already deleted", () => {
    expect(otherTicksLine(1)).toContain("1 tick on public roadmaps");
    expect(otherTicksLine(4)).toContain("removes them");
    expect(deletedLine(1, true)).toBe("1 roadmap or project already deleted. Only the dates and counts remain.");
    expect(deletedLine(2, true)).toBe("2 roadmaps and projects already deleted. Only the dates and counts remain.");
    expect(deletedLine(1, false)).toBe("1 roadmap already deleted. Only the dates and counts remain.");
    expect(deletedLine(2, false)).toBe("2 roadmaps already deleted. Only the dates and counts remain.");
  });
  it("accepts the server's answer and refuses an unknown protection value", () => {
    expect(myData.parse({ can_delete: true, roadmaps: [full], other_ticks: 0, deleted: 0 }).roadmaps).toHaveLength(1);
    expect(myData.safeParse({ can_delete: true, roadmaps: [{ ...full, kept: "other" }], other_ticks: 0, deleted: 0 }).success).toBe(false);
  });
});
