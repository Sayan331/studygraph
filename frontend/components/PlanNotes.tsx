"use client";
/**
 * PlanNotes.tsx - what the subject form made, said at the top of the roadmap: how far the build is, what is left, and the personal part.
 * Why: the learner should see at once what is ready, why something stopped and what to press, what came from a prepared subject, and what was
 * changed for them and why (their own words).
 */
import { useMutation } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { continueBuild, stopBuild } from "@/lib/api";
import { llmHeaders, MissingKeyError, useSettings } from "@/lib/settings";
import { buildLine, day, hoursLine, isBuilding, noteLine, personalLine, stagesOf, type SubjectPlan } from "@/lib/subjects";

type Props = { roadmapId: string; plan: SubjectPlan; titles: Record<string, string>; onStarted: () => void };

export function PlanNotes({ roadmapId, plan, titles, onStarted }: Props) {
  const go = useMutation({ mutationFn: (light: boolean) => continueBuild(roadmapId, llmHeaders(useSettings.getState()), light), onSuccess: onStarted });
  const stop = useMutation({ mutationFn: () => stopBuild(roadmapId), onSuccess: onStarted });
  const stages = stagesOf(plan);
  const building = isBuilding(plan);
  const line = buildLine(plan), hours = hoursLine(plan), personal = personalLine(plan.personal);
  const failed = building ? [] : stages.filter((s) => s.state === "failed");
  const prepared = stages.flatMap((s) => (s.prepared ? [s.prepared] : []));
  const changed = Object.entries(plan.notes).flatMap(([concept, notes]) => notes.filter((n) => n.kind !== "known" && titles[concept]).map((n) => ({ concept, note: n })));
  if (!line && !hours && !personal && prepared.length === 0 && plan.writer !== "chat") return null;
  const error = go.error ?? stop.error;
  const byChat = plan.writer === "chat";
  return (
    <div className="max-h-[40dvh] shrink-0 overflow-y-auto border-b border-line bg-panel2 px-4 py-2 text-sm" data-testid="plan-notes">
      {line && <p role="status" className="flex items-start gap-2">{building && <Loader2 size={16} className="mt-0.5 shrink-0 animate-spin" aria-hidden />}<span>{line}</span></p>}
      {failed.length > 0 && <ul className="mt-1 space-y-0.5 text-muted">{failed.map((s) => <li key={s.stage} className="break-words"><b className="text-white">{s.title}</b>: {s.error || "not planned."}</li>)}</ul>}
      {prepared.map((p) => <p key={p.subject} className="mt-1"><span className="rounded-full border border-ok/60 px-2 py-0.5 text-xs">Prepared</span> {p.title} · version {p.version} · {day(p.published_on)}</p>)}
      {hours && <p className="mt-1 text-muted">{hours}</p>}
      {byChat && <p className="mt-1">Your own chat writes the notes, part by part. <Link href={`/c/${roadmapId}/pack`} className="underline">Open the prompt pack</Link></p>}
      {personal && plan.personal.state !== "failed" && <p className="mt-1" role="status">{personal}</p>}
      {plan.personal.state === "failed" && <p className="mt-1" role="alert">{personal} The roadmap works without it.{plan.personal.error && <span className="text-muted"> {plan.personal.error}</span>}</p>}
      {(building || plan.can_continue) && (
        <div className="mt-1.5 flex flex-wrap gap-2">
          {building && <button type="button" onClick={() => stop.mutate()} disabled={stop.isPending} className="btn-secondary btn-sm disabled:opacity-50">Stop</button>}
          {plan.can_continue && <button type="button" onClick={() => go.mutate(false)} disabled={go.isPending} className="btn-secondary btn-sm disabled:opacity-50">Continue</button>}
          {plan.can_continue && plan.pause === "strong" && <button type="button" onClick={() => go.mutate(true)} disabled={go.isPending} className="btn-secondary btn-sm disabled:opacity-50">Go on with the light model</button>}
        </div>
      )}
      {error && <p role="alert" className="mt-1 text-bad">{error instanceof MissingKeyError ? <>Add your API key in <Link href="/settings" className="underline">Settings</Link> first.</> : error.message}</p>}
      {changed.length > 0 && (
        <details className="mt-1">
          <summary className="cursor-pointer text-muted underline">Which topics, and why</summary>
          <ul className="mt-1 space-y-1">{changed.map(({ concept, note }) => <li key={concept + note.kind} className="break-words"><b>{titles[concept]}</b>. <span className="text-muted">{noteLine(note)}</span></li>)}</ul>
        </details>
      )}
    </div>
  );
}
