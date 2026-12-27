"use client";
/**
 * ConceptAbout.tsx - what the roadmap's file says about one concept: why it matters, how it relates, key terms, practice and interview questions.
 * Why: the concept panel of the graph and the step card of the path show the same texts. Strong answers, expected results and hints stay folded
 * until clicked.
 */
import { Practice, summaryClass } from "./Practice";
import type { PracticeItem } from "@/lib/curated";
import type { Concept } from "@/lib/schemas";

const heading = "mt-4 text-xs font-medium uppercase tracking-wider text-muted";
type Tag = "h3" | "h4";                        // h3 in the concept panel (under its h2), h4 inside a step card (under its h3)

export function ConceptText({ concept, tag: H = "h4" }: { concept: Concept; tag?: Tag }) {
  return (
    <div className="break-words">
      {concept.why_it_matters && (<>
        <H className={heading}>Why it matters</H>
        <p className="mt-1 whitespace-pre-line text-sm leading-relaxed">{concept.why_it_matters}</p>
      </>)}
      {concept.relates_to_summary && (<>
        <H className={heading}>How it relates</H>
        <p className="mt-1 whitespace-pre-line text-sm leading-relaxed">{concept.relates_to_summary}</p>
      </>)}
      {concept.key_terms.length > 0 && (
        <>
          <H className={heading}>Key terms</H>
          <ul className="mt-1.5 flex flex-wrap gap-1.5">{concept.key_terms.map((t) => <li key={t} className="rounded-full bg-white/10 px-2.5 py-1 text-xs">{t}</li>)}</ul>
        </>
      )}
    </div>
  );
}

export function ConceptWork({ concept, practice, tag: H = "h4" }: { concept: Concept; practice: PracticeItem[]; tag?: Tag }) {
  return (
    <div className="break-words">
      {practice.length > 0 && (
        <>
          <H className={heading}>Practice</H>
          <ul className="mt-2 space-y-2">{practice.map((p, i) => <Practice key={i} item={p} />)}</ul>
        </>
      )}
      {concept.interview_questions.length > 0 && (
        <>
          <H className={heading}>Interview questions</H>
          <ul className="mt-2 space-y-3">
            {concept.interview_questions.map((q, i) => (
              <li key={i} className="text-sm leading-snug">
                <p className="whitespace-pre-line font-medium">{q.question}</p>
                {q.follow_ups.length > 0 && (
                  <>
                    <p className="mt-1 text-xs text-muted">Follow-ups</p>
                    <ul className="ml-4 list-disc text-muted">{q.follow_ups.map((f) => <li key={f} className="whitespace-pre-line">{f}</li>)}</ul>
                  </>
                )}
                {q.strong_answer_includes.length > 0 && (
                  <details className="mt-1">
                    <summary className={summaryClass}>A strong answer includes</summary>
                    <ul className="ml-4 mt-1 list-disc text-muted">{q.strong_answer_includes.map((a) => <li key={a} className="whitespace-pre-line">{a}</li>)}</ul>
                  </details>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
