/**
 * pack.ts - the prompt pack's data: what the server answers, and the few sentences the screen makes from it (pure, unit-tested).
 * Why: a learner whose own chat writes the notes copies one prompt per part and pastes the answer back. The server builds the prompts and checks
 * the answers; the screen only shows them.
 */
import { z } from "zod";
import { stageState } from "./subjects";

export const packTopic = z.object({ id: z.string(), title: z.string(), done: z.boolean(), video: z.boolean() });
export type PackTopic = z.infer<typeof packTopic>;
export const packPart = z.object({ number: z.number(), topics: z.array(packTopic) });
export type PackPart = z.infer<typeof packPart>;
export const packStage = z.object({ stage: z.string(), title: z.string(), state: stageState, topics: z.number(), written: z.number(), parts: z.array(packPart) });
export type PackStage = z.infer<typeof packStage>;
export const packView = z.object({ stages: z.array(packStage), topics_per_part: z.number(), max_upload_bytes: z.number() });
export type PackView = z.infer<typeof packView>;
export const packPrompt = z.object({ stage: z.string(), part: z.number(), parts: z.number(), prompt: z.string() });
export type PackPrompt = z.infer<typeof packPrompt>;
const problem = z.object({ id: z.string(), title: z.string(), messages: z.array(z.string()) });
export type PackProblem = z.infer<typeof problem>;
export const packResult = z.object({
  added: z.array(packTopic), problems: z.array(problem), videos_left_out: z.array(problem), hints: z.array(problem), general: z.array(z.string()),
  shared_videos: z.array(z.string()).default([]),
  fix_message: z.string(),
});
export type PackResult = z.infer<typeof packResult>;

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** "26 topics in 4 parts. 8 have notes." */
export function stageLine(s: Pick<PackStage, "topics" | "written" | "parts">): string {
  const size = `${plural(s.topics, "topic")} in ${plural(s.parts.length, "part")}.`;
  if (s.written === 0) return `${size} None has notes yet.`;
  if (s.written === s.topics) return `${size} All have notes.`;
  return `${size} ${s.written} ${s.written === 1 ? "has" : "have"} notes.`;
}

export const partDone = (p: PackPart): number => p.topics.filter((t) => t.done).length;

/** True for a part that has notes and not one video, which the screen says in a line of its own. */
export const noVideos = (p: PackPart): boolean => partDone(p) > 0 && !p.topics.some((t) => t.video);

/** One line for the top of an answer's result. */
export function resultLine(r: Pick<PackResult, "added" | "problems" | "videos_left_out">): string {
  const lines = [r.added.length === 0 ? "Nothing was added." : `${plural(r.added.length, "topic")} added.`];
  const bad = r.problems.length, without = r.videos_left_out.length;
  if (bad > 0) lines.push(`${plural(bad, "topic")} ${bad === 1 ? "needs" : "need"} fixing.`);
  if (without > 0) lines.push(`${without} of those added had a video left out.`);
  return lines.join(" ");
}
