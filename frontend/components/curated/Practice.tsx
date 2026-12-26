"use client";
/**
 * Practice.tsx - one practice item of a curated roadmap (an exercise, a check, a task or a stage project).
 * Why: the concept's practice and the stage's project read the same way. The instructions keep their lines and code; the expected result and the
 * hint stay folded until clicked, so the learner can try first.
 */
import { ExternalLink } from "lucide-react";
import { WrittenText } from "../Resources";
import type { PracticeItem } from "@/lib/curated";
import { durationText, safeHref } from "@/lib/format";
import { practiceBlocks } from "@/lib/notes";

export const KIND: Record<PracticeItem["type"], string> = { quick_check: "Quick check", exercise: "Exercise", task: "Task", project: "Project" };

export const summaryClass = "cursor-pointer rounded-lg py-1 font-medium text-accent-text";

export function Fold({ label, text }: { label: string; text: string }) {
  return (
    <details className="mt-1">
      <summary className={summaryClass}>{label}</summary>
      <WrittenText blocks={practiceBlocks(text)} wrap />
    </details>
  );
}

export function PracticeBody({ item }: { item: PracticeItem }) {
  const href = item.url ? safeHref(item.url) : null;
  return (
    <>
      <WrittenText blocks={practiceBlocks(item.instructions)} wrap />
      {href && <p className="mt-1.5"><a className="underline decoration-line underline-offset-2 hover:decoration-accent-text" href={href} target="_blank" rel="noreferrer">Open the page<ExternalLink size={12} className="ml-1 inline" aria-label="opens in a new tab" /></a></p>}
      {item.expected_result && <Fold label="Expected result" text={item.expected_result} />}
      {item.hint && <Fold label="Hint" text={item.hint} />}
    </>
  );
}

export function Practice({ item }: { item: PracticeItem }) {
  return (
    <li className="min-w-0 rounded-xl bg-panel2 p-3 text-sm leading-snug">
      <p className="font-semibold">{item.title}</p>
      <p className="text-xs text-muted">{KIND[item.type]} · {durationText(item.minutes)}</p>
      <PracticeBody item={item} />
    </li>
  );
}
