"use client";
/**
 * PathView.tsx - the learning path as a list: steps in study order, grouped by module, each with its resource, "why next", watch time.
 * Why: this is the phone default (a graph does not fit a phone) and a calm way to study on desktop. Checkboxes are saved on the server per
 * learner: the box ticks at once and is put back with a message if saving fails. Signed out (e.g. on the public sample) each box leads to sign-in instead.
 * A step with no resource says so plainly instead of looking empty.
 */
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Practice, summaryClass } from "./curated/Practice";
import { ModulePrepare } from "./ModulePrepare";
import { StepCard } from "./StepCard";
import { moduleStates } from "@/lib/modules";
import type { PathStep, RoadmapView } from "@/lib/schemas";
import { signInPath } from "@/lib/auth";
import { useAuth } from "@/lib/authStore";
import { doneIdSet, progressLine } from "@/lib/progress";
import { noteLine, type SubjectPlan } from "@/lib/subjects";
import { useProgress } from "@/lib/useProgress";
import { moduleColor } from "@/lib/theme";

type Props = { roadmap: RoadmapView; steps: PathStep[]; selected: string | null; onShowInGraph: (slug: string) => void; plan?: SubjectPlan | null };

export function PathView({ roadmap, steps, selected, onShowInGraph, plan }: Props) {
  const { toggle, error, dismissError } = useProgress(roadmap.id);
  const signedIn = useAuth((s) => s.status === "signedIn");
  const signedOut = useAuth((s) => s.status === "signedOut");
  const pathname = usePathname();
  const done = doneIdSet(roadmap.progress);              // concept ids; the server's answer, or the optimistic guess while a save is in flight
  const practice = new Map(roadmap.concepts.map((c) => [c.id, c.practice ?? []]));

  const states = moduleStates(roadmap, steps);
  const modules = [...roadmap.modules].sort((a, b) => a.position - b.position);
  const videos = steps.filter((s) => s.segments.length > 0).length;
  const articles = steps.filter((s) => s.segments.length === 0 && s.fallback.some((f) => f.kind === "article")).length;
  const waitingSteps = steps.filter((s) => !s.built && s.segments.length === 0 && s.fallback.length === 0).length;       // not a note: nothing yet
  const notes = steps.length - videos - articles - waitingSteps;

  return (
    <div className="mx-auto max-w-3xl px-3 pb-24 pt-4 sm:px-5">
      <div className="rounded-2xl bg-panel2 p-4 text-sm">
        <p className="text-base font-bold">{roadmap.title} path</p>
        <p className="mt-1 text-muted">{steps.length} steps · {videos} with video, {articles} with articles only, {notes} with a written note only{waitingSteps > 0 ? `, ${waitingSteps} not prepared yet` : ""}</p>
        <p className="mt-3 text-sm" data-testid="progress-line">{progressLine(roadmap.progress)}</p>
        {signedOut && <p className="mt-1 text-sm text-muted">Ticks need an account. <Link className="underline hover:text-white" href={signInPath(pathname)}>Sign in to save your progress</Link>.</p>}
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
            {waiting && plan?.module_id === m.id && (
              <ul className="mb-3 space-y-2 rounded-3xl border border-line bg-panel p-4 text-sm">
                {inModule.map((s) => <li key={s.concept_id} className="break-words"><b className="font-medium">{s.concept_title}</b>
                  {(plan.notes[s.concept_id] ?? []).map((n) => <span key={n.kind} className="block text-[13px] text-muted">{noteLine(n)}</span>)}</li>)}
              </ul>
            )}
            {waiting ? <ModulePrepare roadmapId={roadmap.id} moduleId={m.id} title={m.title} concepts={state.concepts} readOnly={roadmap.is_sample} /> : (
            <ol className="space-y-3">
              {inModule.map((s) => {
                const todo = practice.get(s.concept_id) ?? [];
                return (
                  <StepCard key={s.concept_id} step={s} color={moduleColor(mi)} selected={selected === s.concept_slug} signedIn={signedIn} signInHref={signedOut ? signInPath(pathname) : undefined}
                    done={done.has(s.concept_id)} onToggle={() => toggle(s.concept_id, !done.has(s.concept_id))} onShowInGraph={onShowInGraph}
                    after={todo.length > 0 && (
                      <details className="mt-3 text-sm">
                        <summary className={summaryClass}>Practice ({todo.length})</summary>
                        <ul className="mt-2 space-y-2">{todo.map((p, i) => <Practice key={i} item={p} />)}</ul>
                      </details>
                    )}>
                    {(plan?.notes[s.concept_id] ?? []).map((n) => <p key={n.kind} className="mt-2 break-words text-[13px] text-accent-text">{noteLine(n)}</p>)}
                  </StepCard>
                );
              })}
            </ol>)}
          </section>
        );
      })}
    </div>
  );
}
