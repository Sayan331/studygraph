"use client";
/**
 * PathView.tsx - the learning path as a list: steps in study order, grouped by module, each with its resource, "why next", watch time.
 * Why: this is the phone default (a graph does not fit a phone) and a calm way to study on desktop. Checkboxes are saved on the server per
 * learner: the box ticks at once and is put back with a message if saving fails. Signed out (e.g. on the public sample) the boxes are disabled with a "Sign in to save your progress" link.
 * A step with no resource says so plainly instead of looking empty.
 */
import { Check, Network } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ModulePrepare } from "./ModulePrepare";
import { Resources } from "./Resources";
import { moduleStates } from "@/lib/modules";
import type { PathStep, RoadmapView } from "@/lib/schemas";
import { signInPath } from "@/lib/auth";
import { useAuth } from "@/lib/authStore";
import { doneIdSet, progressLine } from "@/lib/progress";
import { useProgress } from "@/lib/useProgress";
import { moduleColor } from "@/lib/theme";

type Props = { roadmap: RoadmapView; steps: PathStep[]; selected: string | null; onShowInGraph: (slug: string) => void };

export function PathView({ roadmap, steps, selected, onShowInGraph }: Props) {
  const { toggle, error, dismissError } = useProgress(roadmap.id);
  const signedIn = useAuth((s) => s.status === "signedIn");
  const signedOut = useAuth((s) => s.status === "signedOut");
  const pathname = usePathname();
  const done = doneIdSet(roadmap.progress);              // concept ids; the server's answer, or the optimistic guess while a save is in flight

  const states = moduleStates(roadmap, steps);
  const modules = [...roadmap.modules].sort((a, b) => a.position - b.position);
  const videos = steps.filter((s) => s.segments.length > 0).length;
  const articles = steps.filter((s) => s.segments.length === 0 && s.fallback.some((f) => f.kind === "article")).length;
  const notes = steps.length - videos - articles;

  return (
    <div className="mx-auto max-w-3xl px-3 pb-24 pt-4 sm:px-5">
      <div className="rounded-2xl bg-panel2 p-4 text-sm">
        <p className="text-base font-bold">{roadmap.title} path</p>
        <p className="mt-1 text-muted">{steps.length} steps · {videos} with video, {articles} with articles only, {notes} with a written note only</p>
        <p className="mt-3 text-sm" data-testid="progress-line">{progressLine(roadmap.progress)}</p>
        {signedOut && <p className="mt-1 text-sm text-muted">The boxes below are switched off while you are signed out. <Link className="underline hover:text-white" href={signInPath(pathname)}>Sign in to save your progress</Link>.</p>}
        <div role="progressbar" aria-label="Roadmap progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={roadmap.progress.percent} className="mt-2 h-1.5 overflow-hidden rounded-full bg-white/10">
          <div className="h-full rounded-full bg-accent transition-[width] duration-300" style={{ width: `${roadmap.progress.percent}%` }} />
        </div>
      </div>
      {error && (
        <div role="alert" className="mt-3 flex items-start gap-3 rounded-2xl border-[0.8px] border-bad/60 bg-bad/10 p-3 text-sm">
          <p className="flex-1">{error}</p>
          <button type="button" onClick={dismissError} className="rounded-full px-2 text-muted hover:text-white" aria-label="Dismiss this message">Dismiss</button>
        </div>
      )}
      {modules.map((m, mi) => {
        const inModule = steps.filter((s) => s.module_id === m.id).sort((a, b) => a.position - b.position);
        const state = states.find((s) => s.moduleId === m.id);
        const waiting = state !== undefined && !state.prepared && inModule.every((s) => !s.built);
        return (
          <section key={m.id} aria-labelledby={`m-${m.id}`}>
            <h2 id={`m-${m.id}`} className="mb-2 mt-7 flex items-center gap-2 text-sm font-medium tracking-wide" style={{ color: moduleColor(mi, 74, 70) }}>
              <span aria-hidden className="size-2.5 rounded-full" style={{ background: moduleColor(mi) }} />{m.title}
              {inModule.length > 0 && !waiting && <span className="ml-auto text-xs font-normal text-muted">{inModule.filter((s) => done.has(s.concept_id)).length} of {inModule.length} done</span>}</h2>
            {waiting ? <ModulePrepare roadmapId={roadmap.id} moduleId={m.id} title={m.title} concepts={state.concepts} readOnly={roadmap.is_sample} /> : (
            <ol className="space-y-3">
              {inModule.map((s) => (
                <li key={s.concept_id} className={`rounded-3xl border-[0.8px] bg-panel p-4 ${selected === s.concept_slug ? "border-white" : "border-line"}`}>
                  <div className="flex items-center gap-3">
                    <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full border-2 text-xs font-bold" style={{ borderColor: moduleColor(mi) }}>{s.position}</span>
                    <div className="min-w-0 flex-1 leading-tight">
                      <h3 className="font-medium">{s.concept_title}</h3>
                      <p className="text-xs text-muted">{s.level}{s.time_label && ` · ${s.time_label}`}</p>
                      {!s.time_is_estimate && s.time_note && <p className="mt-0.5 text-[11px] text-muted">{s.time_note}</p>}
                    </div>
                    <button type="button" onClick={() => onShowInGraph(s.concept_slug)} aria-label={`Show ${s.concept_title} in the graph`} title="Show in graph" className="rounded-full p-2 text-muted hover:bg-panel2"><Network size={18} aria-hidden /></button>
                    <label className={`relative grid size-11 shrink-0 place-items-center sm:size-9 ${signedIn ? "cursor-pointer" : "cursor-not-allowed opacity-40"}`} title={signedIn ? "Mark as done" : "Sign in to save your progress"}>
                      {/* A real checkbox (keyboard and screen readers) drawn as a custom box: 44px tap target on phones, purple when checked.
                          It is hidden with position:absolute, so the label is `relative`: the hidden box stays beside the drawn one. */}
                      <input type="checkbox" className="peer sr-only" disabled={!signedIn} checked={done.has(s.concept_id)} onChange={() => toggle(s.concept_id, !done.has(s.concept_id))} aria-label={`Mark ${s.concept_title} as done`} />
                      <span aria-hidden className="grid size-6 place-items-center rounded-lg border-[1.5px] border-line-strong text-white transition-colors peer-checked:border-accent peer-checked:bg-accent peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-white peer-focus-visible:outline [&>svg]:opacity-0 peer-checked:[&>svg]:opacity-100"><Check size={16} strokeWidth={2.5} /></span>
                    </label>
                  </div>
                  {s.why_next && <p className="mt-2.5 text-[13px] text-muted">{s.why_next}</p>}
                  <div className="mt-3"><Resources step={s} compact /></div>
                </li>
              ))}
            </ol>)}
          </section>
        );
      })}
    </div>
  );
}
