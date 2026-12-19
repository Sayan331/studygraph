/** intake.test.ts - form text -> Intake, and the validation rules that mirror the backend's limits. */
import { describe, expect, it } from "vitest";
import { EMPTY_FORM, splitList, toIntake, validate } from "@/lib/intake";

const form = { ...EMPTY_FORM, topics: "RAG, vector databases ,", targetRole: " ML engineer ", deadlineDays: "30", channels: "@3blue1brown\nStatQuest" };

describe("splitList", () => {
  it("splits on commas and new lines and drops blanks", () => {
    expect(splitList("a, b ,,\n c")).toEqual(["a", "b", "c"]);
    expect(splitList("   ")).toEqual([]);
  });
});

describe("validate", () => {
  it("accepts a normal form", () => expect(validate(form)).toEqual({}));
  it("needs a topic and caps them at five", () => {
    expect(validate({ ...form, topics: "" }).topics).toBeDefined();
    expect(validate({ ...form, topics: "a,b,c,d,e,f" }).topics).toBeDefined();
  });
  it("checks hours, days and lengths", () => {
    expect(validate({ ...form, weeklyHours: "0" }).weeklyHours).toBeDefined();
    expect(validate({ ...form, weeklyHours: "2.5" }).weeklyHours).toBeDefined();
    expect(validate({ ...form, deadlineDays: "abc" }).deadlineDays).toBeDefined();
    expect(validate({ ...form, deadlineDays: "" }).deadlineDays).toBeUndefined();
    expect(validate({ ...form, background: "x".repeat(1001) }).background).toBeDefined();
  });
});

describe("toIntake", () => {
  it("builds the backend shape and trims", () => {
    expect(toIntake(form)).toEqual({
      topics: ["RAG", "vector databases"], goal: "placement", target_role: "ML engineer", background: "", weekly_hours: 10, deadline_days: 30,
      preferred_channels: ["@3blue1brown", "StatQuest"], known_topics: [], answers: [],
    });
  });
  it("keeps only answered questions", () => {
    const i = toIntake(form, [{ question: "Python?", answer: " yes " }, { question: "Maths?", answer: "  " }]);
    expect(i.answers).toEqual([{ question: "Python?", answer: "yes" }]);
  });
  it("sends null for an empty deadline", () => expect(toIntake({ ...form, deadlineDays: "" }).deadline_days).toBeNull());
});
