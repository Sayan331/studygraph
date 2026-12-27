"use client";
/**
 * NodePanel.tsx - details of the selected concept: why it matters, resources, prerequisites and what it unlocks, interview questions.
 * Desktop: a right-hand drawer. Phone: a bottom sheet that shows a short peek (title and first resource) and expands on request.
 * "Find a video" appears only when the concept has none; it calls POST /nodes/{id}/regenerate and shows live progress.
 * On a curated roadmap (`curated` given) there is no search: the links the view does not hold are listed with where they lead, and the file's
 * texts, practice and questions are shown.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronUp, X } from "lucide-react";
import { useState } from "react";
import { ConceptText, ConceptWork } from "./curated/ConceptAbout";
import { Practice } from "./curated/Practice";
import { JobProgress } from "./JobProgress";
import { FIND_VIDEO_STEPS } from "@/lib/jobs";
import { ModulePrepare } from "./ModulePrepare";
import { Resources } from "./Resources";
import { regenerateNode } from "@/lib/api";
import { neighbours, conceptStatus } from "@/lib/graphModel";
import type { Away, AwayLink, ConceptExtra } from "@/lib/curated";
import type { ModuleState } from "@/lib/modules";
import type { Concept, PathStep, RoadmapView } from "@/lib/schemas";
import { noteLine, type SubjectPlan } from "@/lib/subjects";
import { llmHeaders, useSettings } from "@/lib/settings";

type Props = { concept: Concept; step: PathStep | undefined; waitingModule: ModuleState | undefined; roadmap: RoadmapView; phone: boolean; onSelect: (slug: string) => void; onClose: () => void; plan?: SubjectPlan | null; curated?: { away: Away; onOpen: (link: AwayLink) => void; shown: ReadonlySet<string>; extra: ConceptExtra | undefined; generated?: boolean; chat?: boolean } };

export function NodePanel({ concept, step, waitingModule, roadmap, phone, onSelect, onClose, curated, plan }: Props) {
  const [expanded, setExpanded] = useState(false);
  const [startedJob, setJobId] = useState<string | null>(null);
  const latest = roadmap.latest_job;                                // a search started before the tab was closed
  const jobId = startedJob ?? (latest && latest.kind === "regenerate_node" && latest.concept_id === concept.id && latest.status !== "done" ? latest.id : null);
  const qc = useQueryClient();
  const regenerate = useMutation({ mutationFn: () => regenerateNode(concept.id, llmHeaders(useSettings.getState())), onSuccess: (r) => { setJobId(r.job_id); void qc.invalidateQueries({ queryKey: ["roadmap", roadmap.id] }); void qc.invalidateQueries({ queryKey: ["roadmaps"] }); } });
  const { needs, unlocks } = neighbours(roadmap, concept.slug);
  const title = (slug: string) => roadmap.concepts.find((c) => c.slug === slug)?.title ?? slug;
  const moduleTitle = roadmap.modules.find((m) => m.id === concept.module_id)?.title ?? "";
  const status = conceptStatus(step);
  const prepared = plan?.prepared_concepts.includes(concept.id) ?? false;          // copied ready to study: nothing is searched for it
  const peek = phone && !expanded;
  // `curated.generated`: one module of a roadmap built from the subject form. It is viewed like a curated one, but its text and videos are generated.
  const file = curated !== undefined && !curated.generated;
  const chat = curated?.chat ?? false;                       // the learner's own chat writes it: no job searches or rewrites
  const practice = (curated ? curated.extra?.practice : concept.practice) ?? [];

  const inView = (slug: string) => !curated || curated.shown.has(slug);       // a link the view does not hold is one of `away`
  const links = (slugs: string[], away: AwayLink[] = []) => slugs.filter(inView).length + away.length === 0 ? <p className="text-sm text-muted">None</p> : (
    <ul className="flex flex-wrap gap-2">{slugs.filter(inView).map((s) => <li key={s}><button type="button" onClick={() => onSelect(s)} className="rounded-full border border-line px-3 py-1 text-left text-sm hover:bg-panel2">{title(s)}</button></li>)}
      {away.map((a) => <li key={a.slug}><button type="button" onClick={() => curated?.onOpen(a)} className="rounded-full border border-dashed border-line-strong px-3 py-1 text-left text-sm hover:bg-panel2">{a.title} <span className="text-muted">({a.where})</span></button></li>)}</ul>);

  return (
    <aside aria-label={`Details: ${concept.title}`} className={phone
      ? `fixed inset-x-0 bottom-0 z-30 overflow-hidden rounded-t-2xl border-t border-line bg-panel px-4 pb-3 pt-2 shadow-[0_-12px_30px_rgba(0,0,0,.45)] ${expanded ? "h-[82dvh] overflow-y-auto" : "h-[30dvh]"}`
      : "h-full w-[380px] shrink-0 overflow-y-auto border-l border-line bg-panel p-5"}>
      {phone && <button type="button" onClick={() => setExpanded(!expanded)} aria-expanded={expanded} className="mx-auto mb-2 flex items-center gap-1 text-xs text-muted">
        {expanded ? <ChevronDown size={16} aria-hidden /> : <ChevronUp size={16} aria-hidden />}{expanded ? "Show less" : "Show more"}</button>}
      <div className="flex items-start justify-between gap-3">
        <div><p className="text-xs text-muted">{moduleTitle} · {concept.level}{curated?.extra?.priority && ` · priority: ${curated.extra.priority}`}{step?.time_label && ` · ${step.time_label}`}{roadmap.progress.done_concept_ids.includes(concept.id) && <span className="text-accent-text"> · Done</span>}</p><h2 className="mt-1 text-2xl font-normal leading-tight tracking-[-0.03em]">{concept.title}</h2></div>
        <button type="button" onClick={onClose} aria-label="Close details" className="rounded-full p-1.5 hover:bg-panel2"><X size={18} aria-hidden /></button>
      </div>

      {(plan?.notes[concept.id] ?? []).map((n) => <p key={n.kind} className="mt-2 break-words text-sm text-accent-text">{noteLine(n)}</p>)}

      {(file || chat) && concept.description && <p className="mt-3 whitespace-pre-line break-words text-sm leading-relaxed">{concept.description}</p>}

      {step && <div className="mt-3"><Resources step={step} compact={peek} curated={file} /></div>}
      {!step && waitingModule && <div className="mt-3"><ModulePrepare roadmapId={roadmap.id} moduleId={waitingModule.moduleId} title={waitingModule.title} concepts={waitingModule.concepts} readOnly={roadmap.is_sample} /></div>}
      {!step && !waitingModule && <p className="mt-3 rounded-xl border border-line p-3 text-sm text-muted">Resources for this concept are not prepared yet.</p>}

      {!peek && (
        <>
          {step && <p className="mt-3 text-xs text-muted">{step.time_note}</p>}
          {file ? <ConceptText concept={concept} tag="h3" /> : <p className="mt-4 text-sm leading-relaxed">{concept.why_it_matters}</p>}
          {status !== "video" && step && !roadmap.is_sample && !file && !prepared && !chat && (
            <div className="mt-4">
              {!jobId && <button type="button" onClick={() => regenerate.mutate()} disabled={regenerate.isPending} className="btn-secondary btn-sm hover:bg-panel2 disabled:opacity-50">Find a video for this concept</button>}
              {regenerate.isError && <p role="alert" className="mt-2 text-sm text-bad">{regenerate.error.message}</p>}
              {jobId && <JobProgress key={jobId} jobId={jobId} steps={FIND_VIDEO_STEPS} onDone={() => { for (const key of ["path", "roadmap", "stage"]) void qc.invalidateQueries({ queryKey: [key, roadmap.id] }); }}
                again={{ label: "Try again", start: () => regenerateNode(concept.id, llmHeaders(useSettings.getState())) }} onRetry={setJobId} />}
            </div>
          )}
          <h3 className="mt-5 text-xs font-medium uppercase tracking-wider text-muted">Needs first</h3>{links(needs, curated?.away.needs)}
          <h3 className="mt-4 text-xs font-medium uppercase tracking-wider text-muted">Unlocks</h3>{links(unlocks, curated?.away.unlocks)}
          {file ? <ConceptWork concept={concept} practice={practice} tag="h3" /> : (<>
          {practice.length > 0 && (
            <>
              <h3 className="mt-5 text-xs font-medium uppercase tracking-wider text-muted">Practice</h3>
              <ul className="mt-2 space-y-2">{practice.map((p, i) => <Practice key={i} item={p} />)}</ul>
            </>
          )}
          <h3 className="mt-5 text-xs font-medium uppercase tracking-wider text-muted">Interview questions</h3>
          <ul className="mt-2 space-y-3">
            {concept.interview_questions.map((q) => (
              <li key={q.question} className="text-sm">
                <details><summary className="cursor-pointer font-medium">{q.question}</summary>
                  <p className="mt-2 text-xs font-semibold text-muted">A strong answer includes</p>
                  <ul className="ml-4 list-disc text-muted">{q.strong_answer_includes.map((a) => <li key={a}>{a}</li>)}</ul>
                  {q.follow_ups.length > 0 && <><p className="mt-2 text-xs font-semibold text-muted">Follow-ups</p><ul className="ml-4 list-disc text-muted">{q.follow_ups.map((f) => <li key={f}>{f}</li>)}</ul></>}
                </details>
              </li>
            ))}
          </ul>
          </>)}
        </>
      )}
    </aside>
  );
}
