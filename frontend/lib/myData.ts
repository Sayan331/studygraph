/**
 * myData.ts - the words on the "My data" page (pure functions, unit-tested).
 * Why: the page has to say exactly what is stored, what a delete removes and what it keeps. Keeping the sentences in one place keeps the page
 * and the two confirmation boxes saying the same thing.
 */
import type { StoredRoadmap } from "./schemas";

const count = (n: number, one: string, many = `${one}s`): string => `${n} ${n === 1 ? one : many}`;

/** What is stored for one roadmap, one line per kind of thing. */
export function storedLines(r: StoredRoadmap): string[] {
  if (r.is_project) return [...r.projects.flatMap(projectLines), ...(r.jobs > 0 ? [`${count(r.jobs, "job record")} (what ran, when, and what it used)`] : [])];
  const lines = [r.kept === "curated" ? "Its title and topics" : "Its title, topics and what you typed to make it"];
  if (r.study_profile) lines.push("Your study profile for it (level and goal)");
  if (r.form) lines.push("The subjects chosen on the form, with the words of yours that are their reasons");
  if (r.concepts > 0) lines.push(`${count(r.modules, "module")} with ${count(r.concepts, "concept")}`);
  if (r.resources) lines.push("Videos and articles chosen for its concepts");
  if (r.ticks > 0) lines.push(count(r.ticks, "tick"));
  if (r.jobs > 0) lines.push(`${count(r.jobs, "job record")} (what ran, when, and what it used)`);
  return [...lines, ...r.projects.flatMap(projectLines)];
}

/** What a project adds: no file is kept, only the short quotes, the questions and what the learner typed. */
function projectLines(p: StoredRoadmap["projects"][number]): string[] {
  const from = p.kind === "repo" ? "its files (no file itself is kept)" : "your answers";
  const lines = [p.kind === "repo" ? "The repository's name and what you typed about your part" : "The project's name and your answers about it"];
  if (p.findings > 0) lines.push(`${count(p.findings, "short quote")} from ${from}`);
  if (p.questions > 0) lines.push(`${count(p.questions, "question")} with answers`);
  if (p.reasons > 0) lines.push(count(p.reasons, "reason you typed", "reasons you typed"));
  return lines;
}

export const protectedNote = (kept: StoredRoadmap["kept"]): string =>
  kept === "" ? "" : `This is ${kept === "curated" ? "a curated roadmap" : "the public sample"}. It cannot be deleted here, not even by its owner.`;

/** What has to be typed, exactly, before "Delete everything" works. */
export const CONFIRM_WORD = "DELETE";

export const KEPT_ALWAYS = [
  "Empty rows with their dates and counts (jobs, searches, transcripts), so the daily limits stay correct.",
  "Database backups made by hand. They still hold the old data until they are deleted.",
];

export const KEPT_EVERYTHING = [
  ...KEPT_ALWAYS,
  "Your sign-in account (your email address).",
  "Public and curated roadmaps.",
  "The shared library of video titles and transcripts, which is not tied to you.",
];

export const otherTicksLine = (n: number): string =>
  `You also have ${count(n, "tick")} on public roadmaps. "Delete everything" removes ${n === 1 ? "it" : "them"}; the roadmaps stay.`;

export const deletedLine = (n: number, withProjects: boolean): string =>
  `${withProjects ? count(n, "roadmap or project", "roadmaps and projects") : count(n, "roadmap")} already deleted. Only the dates and counts remain.`;
