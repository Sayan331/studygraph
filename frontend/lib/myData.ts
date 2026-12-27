/**
 * myData.ts - the words on the "My data" page (pure functions, unit-tested).
 * Why: the page has to say exactly what is stored, what a delete removes and what it keeps. Keeping the sentences in one place keeps the page
 * and the two confirmation boxes saying the same thing.
 */
import type { StoredRoadmap } from "./schemas";

const count = (n: number, one: string, many = `${one}s`): string => `${n} ${n === 1 ? one : many}`;

/** What is stored for one roadmap, one line per kind of thing. */
export function storedLines(r: StoredRoadmap): string[] {
  const lines = [r.kept === "curated" ? "Its title and topics" : "Its title, topics and what you typed to make it"];
  if (r.study_profile) lines.push("Your study profile for it (level and goal)");
  if (r.concepts > 0) lines.push(`${count(r.modules, "module")} with ${count(r.concepts, "concept")}`);
  if (r.resources) lines.push("Videos and articles chosen for its concepts");
  if (r.ticks > 0) lines.push(count(r.ticks, "tick"));
  if (r.jobs > 0) lines.push(`${count(r.jobs, "job record")} (what ran, when, and what it used)`);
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

export const deletedLine = (n: number): string => `${count(n, "roadmap")} already deleted. Only the dates and counts remain.`;
