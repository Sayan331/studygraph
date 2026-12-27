"use client";
/**
 * PlanNotes.tsx - what the subject form made, said at the top of the roadmap: prepared or not, subjects still to come, the personal part.
 * Why: the learner should see at once what came from a prepared subject, what was changed for them and why (their own words), and what is left.
 */
import { useMutation } from "@tanstack/react-query";
import Link from "next/link";
import { retryPersonalPart } from "@/lib/api";
import { llmHeaders, MissingKeyError, useSettings } from "@/lib/settings";
import { day, noteLine, personalLine, type SubjectPlan } from "@/lib/subjects";

type Props = { roadmapId: string; plan: SubjectPlan; titles: Record<string, string>; onStarted: () => void };

export function PlanNotes({ roadmapId, plan, titles, onStarted }: Props) {
  const retry = useMutation({ mutationFn: () => retryPersonalPart(roadmapId, llmHeaders(useSettings.getState())), onSuccess: onStarted });
  const later = plan.subjects.filter((s) => s.state === "later").map((s) => s.name);
  const changed = Object.entries(plan.notes).flatMap(([concept, notes]) => notes.filter((n) => n.kind !== "known" && titles[concept]).map((n) => ({ concept, note: n })));
  const personal = personalLine(plan.personal);
  if (!plan.prepared && later.length === 0 && !personal) return null;
  return (
    <div className="max-h-[40dvh] shrink-0 overflow-y-auto border-b border-line bg-panel2 px-4 py-2 text-sm" data-testid="plan-notes">
      {plan.prepared && <p><span className="rounded-full border border-ok/60 px-2 py-0.5 text-xs">Prepared</span> {plan.prepared.title} · version {plan.prepared.version} · {day(plan.prepared.published_on)}</p>}
      {later.length > 0 && <p className="mt-1 text-muted">Still to come, one subject at a time: {later.join(", ")}.</p>}
      {personal && plan.personal.state !== "failed" && <p className="mt-1" role="status">{personal}</p>}
      {plan.personal.state === "failed" && (
        <div role="alert" className="mt-1">
          <p>{personal} The roadmap works without it.{plan.personal.error && <span className="text-muted"> {plan.personal.error}</span>}</p>
          <button type="button" onClick={() => retry.mutate()} disabled={retry.isPending} className="btn-secondary btn-sm mt-1.5 disabled:opacity-50">Try again</button>
          {retry.isError && <p className="mt-1 text-bad">{retry.error instanceof MissingKeyError ? <>Add your API key in <Link href="/settings" className="underline">Settings</Link> first.</> : retry.error.message}</p>}
        </div>
      )}
      {changed.length > 0 && (
        <details className="mt-1">
          <summary className="cursor-pointer text-muted underline">Which topics, and why</summary>
          <ul className="mt-1 space-y-1">{changed.map(({ concept, note }) => <li key={concept + note.kind} className="break-words"><b>{titles[concept]}</b>. <span className="text-muted">{noteLine(note)}</span></li>)}</ul>
        </details>
      )}
    </div>
  );
}
