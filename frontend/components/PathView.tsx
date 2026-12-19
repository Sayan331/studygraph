"use client";
/**
 * PathView.tsx - the learning path as a list: steps in study order, grouped by module, each with its resource, "why next", watch time.
 * Why: this is the phone default (a graph does not fit a phone) and a calm way to study on desktop. Checkboxes are saved in this browser only
 * until sign-in arrives. A step with no resource says so plainly instead of looking empty.
 */
import { Check, Network } from "lucide-react";
import { ModulePrepare } from "./ModulePrepare";
import { Resources } from "./Resources";
import { moduleStates } from "@/lib/modules";
import type { PathStep, RoadmapView } from "@/lib/schemas";
import { useLocalSet } from "@/lib/useLocalSet";
import { moduleColor } from "@/lib/theme";

type Props = { roadmap: RoadmapView; steps: PathStep[]; selected: string | null; onShowInGraph: (slug: string) => void };

export function PathView({ roadmap, steps, selected, onShowInGraph }: Props) {
  const storeKey = `studygraph.done.${roadmap.id}`;
  const [done, toggle] = useLocalSet(storeKey);

  const states = moduleStates(roadmap, steps);
  const modules = [...roadmap.modules].sort((a, b) => a.position - b.position);
  const videos = steps.filter((s) => s.segments.length > 0).length;
  const articles = steps.filter((s) => s.segments.length === 0 && s.fallback.some((f) => f.kind === "article")).length;
  const notes = steps.length - videos - articles;

  return (
    <div className="mx-auto max-w-3xl px-3 pb-24 pt-4 sm:px-5">
      <div className="rounded-2xl bg-panel2 p-4 text-sm">
        <p className="text-base font-bold">{roadmap.title} path</p>
        <p className="mt-1 text-muted">{steps.length} steps · {videos} with video, {articles} with articles only, {notes} with a written note only · {done.size} done</p>
      </div>
      {modules.map((m, mi) => {
        const inModule = steps.filter((s) => s.module_id === m.id).sort((a, b) => a.position - b.position);
        const state = states.find((s) => s.moduleId === m.id);
        const waiting = state !== undefined && !state.prepared && inModule.every((s) => !s.built);
        return (
          <section key={m.id} aria-labelledby={`m-${m.id}`}>
            <h2 id={`m-${m.id}`} className="mb-2 mt-7 flex items-center gap-2 text-sm font-medium tracking-wide" style={{ color: moduleColor(mi, 74, 70) }}>
              <span aria-hidden className="size-2.5 rounded-full" style={{ background: moduleColor(mi) }} />{m.title}</h2>
            {waiting ? <ModulePrepare roadmapId={roadmap.id} moduleId={m.id} title={m.title} concepts={state.concepts} /> : (
            <ol className="space-y-3">
              {inModule.map((s) => (
                <li key={s.concept_id} className={`rounded-3xl border-[0.8px] bg-panel p-4 ${selected === s.concept_slug ? "border-white" : "border-line"}`}>
                  <div className="flex items-center gap-3">
                    <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full border-2 text-xs font-bold" style={{ borderColor: moduleColor(mi) }}>{s.position}</span>
                    <div className="min-w-0 flex-1 leading-tight">
                      <h3 className="font-medium">{s.concept_title}</h3>
                      <p className="text-xs text-muted">{s.level} · est. {s.est_minutes} min{s.watch_minutes > 0 ? ` · ${Number(s.watch_minutes.toFixed(1))} min video` : ""}</p>
                    </div>
                    <button type="button" onClick={() => onShowInGraph(s.concept_slug)} aria-label={`Show ${s.concept_title} in the graph`} title="Show in graph" className="rounded-full p-2 text-muted hover:bg-panel2"><Network size={18} aria-hidden /></button>
                    <label className="grid size-11 shrink-0 cursor-pointer place-items-center sm:size-9" title="Mark as done">
                      {/* A real checkbox (keyboard and screen readers) drawn as a custom box: 44px tap target on phones, purple when checked. */}
                      <input type="checkbox" className="peer sr-only" checked={done.has(s.concept_slug)} onChange={() => toggle(s.concept_slug)} aria-label={`Mark ${s.concept_title} as done`} />
                      <span aria-hidden className="grid size-6 place-items-center rounded-lg border-[1.5px] border-line-strong text-white transition-colors peer-checked:border-accent peer-checked:bg-accent peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-white peer-focus-visible:outline [&>svg]:opacity-0 peer-checked:[&>svg]:opacity-100"><Check size={16} strokeWidth={2.5} /></span>
                    </label>
                  </div>
                  {s.why_next && <p className="mt-2.5 line-clamp-2 text-[13px] text-muted">{s.why_next}</p>}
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
