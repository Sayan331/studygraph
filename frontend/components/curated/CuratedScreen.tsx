"use client";
/**
 * CuratedScreen.tsx - a curated roadmap: stages, then the modules of one stage, then the concepts of one module, each as a graph or a path.
 * Why: hundreds of concepts do not fit one screen. The overview is loaded once; a stage's concepts are loaded when that stage is opened.
 * Where you are is kept in the address (?stage=..&module=..), so the browser's Back button goes up a level and a link can point anywhere.
 * The "Interview first" switch hides the other concepts on every level; the choice is remembered, and ticks are the same in both lists. A stage with
 * nothing marked keeps its card and says that its topics are in the full roadmap.
 * A public roadmap opens signed out: the banner says how to sign in (to tick) and how to ask for access (to build one's own).
 * A roadmap built from the subject form with several subjects is shown here too (`built`): each subject is a stage that may still be waiting,
 * the build's progress is said at the top, a stage's notes are written when it is first opened, and each module has its "Prepare" card.
 */
import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { GraphView } from "../graph/GraphView";
import { ModulePanel } from "../ModulePanel";
import { ModulePrepare } from "../ModulePrepare";
import { NodePanel } from "../NodePanel";
import { PlanNotes } from "../PlanNotes";
import { StepCard } from "../StepCard";
import { AccessLink } from "../AccessLink";
import { SamplesBack } from "../SamplesBack";
import { RoadmapAbout, StageAbout } from "./About";
import { CardGraph } from "./CardGraph";
import { CardList } from "./CardList";
import { ConceptText, ConceptWork } from "./ConceptAbout";
import { summaryClass } from "./Practice";
import { StageNote } from "./StageNote";
import { fromChat } from "@/lib/subjects";
import { ApiError, getStage, getStages } from "@/lib/api";
import { signInPath } from "@/lib/auth";
import { useAuth } from "@/lib/authStore";
import { useHealth } from "@/lib/health";
import { moduleStates } from "@/lib/modules";
import { awayLinks, conceptCount, interviewIds, listProgress, moduleCards, moduleLinks, moduleNeeds, moduleRoadmap, moduleSteps, placeQuery, readPlace, stageCards, stageLinks, tickOverview, withProgress, type AwayLink, type CuratedOverview, type ModuleNeed, type Place } from "@/lib/curated";
import { doneIdSet, progressLine } from "@/lib/progress";
import { moduleColor } from "@/lib/theme";
import { useListChoice, type ListChoice } from "@/lib/useListChoice";
import { PHONE_QUERY, useMediaQuery } from "@/lib/useMediaQuery";
import { useProgress } from "@/lib/useProgress";
import { useSubjectPlan } from "@/lib/useSubjectPlan";

const noPrepare = () => {};           // a curated roadmap is never prepared (a built one is, module by module)

export function CuratedScreen({ id }: { id: string }) {
  const phone = useMediaQuery(PHONE_QUERY);
  const signedIn = useAuth((s) => s.status === "signedIn");
  const signedOut = useAuth((s) => s.status === "signedOut");
  const params = useSearchParams();
  const place = readPlace(params);
  const query = params.toString();
  const overview = useQuery({ queryKey: ["stages", id], queryFn: () => getStages(id) });
  const stage = overview.data?.stages.find((s) => s.id === place.stage);
  const loaded = useQuery({ queryKey: ["stage", id, stage?.id], queryFn: () => getStage(id, stage!.id), enabled: !!stage && stage.modules.length > 0 });
  const built = overview.data?.built === true;
  const subjectsOn = useHealth().data?.subjects === true;
  const { plan, refresh } = useSubjectPlan(id, built && signedIn && subjectsOn);
  const [prepareId, setPrepareId] = useState<string | null>(null);
  const prepareModule = useCallback((moduleId: string) => setPrepareId(moduleId), [setPrepareId]);
  const { toggle, error, dismissError } = useProgress<CuratedOverview>(id, { key: ["stages", id], apply: tickOverview });
  const shown = place.view ?? (phone ? "path" : "graph");
  const theModule = stage?.modules.find((m) => m.id === place.module);
  const level = theModule ? "concepts" : stage ? "modules" : "stages";
  const [choice, choose] = useListChoice();
  const marked = useMemo(() => (overview.data ? interviewIds(overview.data) : new Set<string>()), [overview.data]);
  const interview = choice === "interview" && place.list !== "all" && marked.size > 0;
  const only = interview ? marked : null;

  // Where you go is written into the address; Next.js re-renders from it. A new level is a new history entry, a tab or a concept is not.
  const go = useCallback((next: Partial<Place>, mode: "push" | "replace" = "push") => {
    const url = `${window.location.pathname}${placeQuery({ ...readPlace(new URLSearchParams(window.location.search)), ...next })}`;
    if (mode === "push") window.history.pushState(null, "", url); else window.history.replaceState(null, "", url);
  }, []);
  const pick = useCallback((next: ListChoice) => { choose(next); go({ list: null }, "replace"); }, [choose, go]);
  const openStage = useCallback((stageId: string) => go({ stage: stageId, module: null, concept: null }), [go]);
  const openModule = useCallback((moduleId: string) => go({ module: moduleId, concept: null }), [go]);
  const select = useCallback((slug: string | null) => { if (slug) setPrepareId(null); go({ concept: slug }, "replace"); }, [go, setPrepareId]);
  const openAway = useCallback((link: AwayLink) => go({ stage: link.stageId, module: link.moduleId, concept: link.slug, ...(link.listed ? {} : { list: "all" as const }) }), [go]);
  const openNeed = useCallback((need: ModuleNeed) => go({ stage: need.stageId, module: need.moduleId, concept: null, ...(need.listed ? {} : { list: "all" as const }) }), [go]);

  const roadmapTitle = overview.data?.title;          // the browser tab names the roadmap
  useEffect(() => {
    if (!roadmapTitle) return;
    const before = document.title;
    document.title = `${roadmapTitle} · StudyGraph`;
    return () => { document.title = before; };
  }, [roadmapTitle]);

  // After moving between levels the focus would be lost with the thing that was pressed: put it on the new heading.
  const heading = useRef<HTMLHeadingElement>(null);
  const seen = useRef<string | null>(null);
  const spot = `${place.stage}/${place.module}`;
  useEffect(() => {
    if (!overview.data) return;
    if (seen.current !== null && seen.current !== spot) heading.current?.focus({ preventScroll: true });
    seen.current = spot;
  }, [spot, overview.data]);

  const view = loaded.data;
  const roadmap = useMemo(() => (view && overview.data ? withProgress(view.roadmap, overview.data.progress) : null), [view, overview.data]);
  const moduleId = theModule ? place.module : null;
  const onlyIds = interview ? marked : null;                  // the same set as `only`; stable, so the memos below are
  const small = useMemo(() => (roadmap && moduleId ? moduleRoadmap(roadmap, moduleId, onlyIds) : null), [roadmap, moduleId, onlyIds]);
  const steps = useMemo(() => (view && moduleId ? moduleSteps(view.steps, moduleId, onlyIds) : []), [view, moduleId, onlyIds]);
  const shownSlugs = useMemo(() => new Set(small?.concepts.map((c) => c.slug)), [small]);
  // whether the open module has its videos is a matter of the whole module, whichever list is shown
  const moduleState = useMemo(() => (roadmap && view && moduleId ? moduleStates(roadmap, view.steps).find((m) => m.moduleId === moduleId) : undefined), [roadmap, view, moduleId]);
  const chat = !!stage && fromChat(plan, stage.id);          // the learner's own chat writes this subject: nothing here is prepared by a job
  const unprepared = built && !chat && moduleState && !moduleState.prepared ? moduleState : undefined;

  if (overview.isError) return <p role="alert" className="m-6 rounded-lg border border-line bg-panel p-4">{overview.error instanceof ApiError && overview.error.status === 404 ? "This roadmap does not exist (or is not yours)." : overview.error.message}</p>;
  if (!overview.data || phone === null) return <p role="status" className="m-6 text-muted">Loading roadmap…</p>;

  const o = overview.data;
  const stageIndex = stage ? o.stages.indexOf(stage) : -1;
  const moduleIndex = stage && theModule ? stage.modules.indexOf(theModule) : -1;
  const done = doneIdSet(o.progress);
  const concept = small?.concepts.find((c) => c.slug === place.concept);
  const step = steps.find((s) => s.concept_slug === place.concept);
  const cards = level === "stages" ? stageCards(o, only) : stage ? moduleCards(o, stage, only) : [];
  const links = level === "stages" ? stageLinks(o) : stage ? moduleLinks(o, stage) : [];
  const hue = level === "stages" ? (i: number) => i : (i: number) => stageIndex + i;
  const shownCount = conceptCount(o, only);
  const signInHref = signedOut ? signInPath(`/c/${o.id}${query ? `?${query}` : ""}`) : undefined;          // back to this very place
  const progress = listProgress(o, only);
  const empty = level === "concepts" ? small !== null && small.concepts.length === 0 : cards.length === 0 && !!only;
  const folded = phone && shown === "graph";
  const aboutBlock = built ? null : level === "stages" ? <RoadmapAbout overview={o} interview={interview} folded={folded} /> : stage ? <StageAbout stage={stage} interview={interview} folded={folded} /> : null;
  const listName = built ? "Must-know first" : "Interview first";
  const marking = built ? "marked must-know" : "marked Interview first";
  const notPlanned = built && level === "modules" && stage!.modules.length === 0;
  const listClass = (t: ListChoice) => `rounded-full px-3 py-1.5 text-sm ${(interview ? "interview" : "full") === t ? "bg-accent font-medium text-white" : "text-muted hover:bg-panel2"}`;
  const tabClass = (t: "graph" | "path") => `rounded-full px-4 py-1.5 text-sm ${shown === t ? "bg-white font-medium text-ink" : "text-muted hover:bg-panel2"}`;
  const crumb = "rounded-full px-2 py-1 text-muted underline decoration-line underline-offset-2 hover:text-white";

  const levelTitle = theModule?.title ?? stage?.title ?? o.title;
  // the roadmap's title is shown once: as the heading on the front level, in the top bar below it
  const about = [o.is_sample ? "Public" : "", level === "stages" ? "" : o.title, `${shownCount} concepts`, `${o.stages.length} ${built ? "subjects" : "stages"}`].filter(Boolean).join(" · ");
  const title = <h1 ref={heading} tabIndex={-1} className="min-w-0 flex-1 basis-40 px-2 py-1 text-sm font-medium outline-none">{levelTitle}</h1>;

  return (
    <div className="flex h-[calc(100dvh-56px)] flex-col">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line bg-panel px-4 py-2">
        <div role="tablist" aria-label="View" className="flex gap-1">
          <button role="tab" type="button" aria-selected={shown === "graph"} className={tabClass("graph")} onClick={() => go({ view: "graph" }, "replace")}>Graph</button>
          <button role="tab" type="button" aria-selected={shown === "path"} className={tabClass("path")} onClick={() => go({ view: "path" }, "replace")}>Path</button>
        </div>
        {marked.size > 0 && (
          <div role="group" aria-label="Which concepts" className="flex gap-1 rounded-full border border-line">
            <button type="button" aria-pressed={interview} className={listClass("interview")} onClick={() => pick("interview")}>{listName} · {marked.size}</button>
            <button type="button" aria-pressed={!interview} className={listClass("full")} onClick={() => pick("full")}>Full roadmap · {conceptCount(o)}</button>
          </div>
        )}
        {/* on a phone the counts at the front are already on the switch */}
        <p className={`ml-auto min-w-0 truncate text-xs text-muted sm:text-sm ${level === "stages" && marked.size > 0 && !o.is_sample ? "max-sm:hidden" : ""}`}>{about}</p>
      </div>
      <nav aria-label="Where you are" className="flex min-w-0 flex-wrap items-center gap-1 border-b border-line bg-panel px-2 py-1 text-sm">
        {o.is_sample && (
          <>
            <SamplesBack />
            <ChevronRight size={14} aria-hidden className="shrink-0 text-muted" />
          </>
        )}
        {level === "stages" ? title : (
          <>
            <button type="button" className={`${crumb} shrink-0`} onClick={() => go({ stage: null, module: null, concept: null })}>{built ? "All subjects" : "All stages"}</button>
            <ChevronRight size={14} aria-hidden className="shrink-0 text-muted" />
            {level === "modules" ? title : (
              <>
                <button type="button" className={`${crumb} max-w-[45%] truncate`} onClick={() => go({ module: null, concept: null })}>{stage!.title}</button>
                <ChevronRight size={14} aria-hidden className="shrink-0 text-muted" />
                {title}
              </>
            )}
          </>
        )}
      </nav>
      {o.is_sample && signInHref && (
        <p className="border-b border-line bg-panel2 px-4 py-1.5 text-sm text-muted">Free to read. <Link className="underline hover:text-white" href={signInHref}>Sign in</Link> to save your ticks. To build your own roadmap, <AccessLink />.</p>
      )}
      {error && (
        <div role="alert" className="flex items-start gap-3 border-b border-bad/60 bg-bad/10 px-4 py-2 text-sm">
          <p className="flex-1">{error}</p>
          <button type="button" onClick={dismissError} className="rounded-full px-2 text-muted hover:text-white" aria-label="Dismiss this message">Dismiss</button>
        </div>
      )}
      {built && plan && level === "stages" && <PlanNotes roadmapId={o.id} plan={plan} titles={{}} onStarted={refresh} />}
      {built && stage && <StageNote key={stage.id} roadmapId={o.id} stage={stage} plan={plan} onStarted={refresh} />}
      {unprepared && shown === "graph" && (
        <p className="flex flex-wrap items-center gap-2 border-b border-line bg-panel2 px-4 py-1.5 text-sm text-muted">This module has no videos yet.
          <button type="button" onClick={() => { select(null); setPrepareId(unprepared.moduleId); }} className="btn-secondary btn-sm">Prepare this module</button></p>
      )}
      <div className="flex min-h-0 flex-1">
        <div className="relative min-w-0 flex-1" role="tabpanel">
          {notPlanned ? (
            <p className="m-6 rounded-lg border border-line bg-panel p-4">This subject has no topics yet. They appear here when it has been planned.</p>
          ) : empty ? (
            <div className="m-6 rounded-lg border border-line bg-panel p-4">
              <p>{level === "modules" ? `Nothing in this ${built ? "subject" : "stage"} is ${marking}. Its topics are in the full roadmap.` : `Nothing here is ${marking}.`}</p>
              <button type="button" onClick={() => pick("full")} className="btn-secondary btn-sm mt-3">Show the full roadmap</button>
            </div>
          ) : level !== "concepts" ? (
            shown === "graph" ? (
              <div className="flex h-full flex-col">
                {aboutBlock && <div className="max-h-[55%] shrink-0 overflow-y-auto border-b border-line px-4 py-2.5">{aboutBlock}</div>}
                <div className="min-h-0 flex-1">
                  <CardGraph key={`${spot}/${interview}`} cards={cards} links={links} kind={level === "stages" ? "stage" : "module"} hue={hue} phone={phone} onOpen={level === "stages" ? openStage : openModule} />
                </div>
              </div>
            ) : (
              <div className="relative h-full overflow-y-auto">
                <div className="mx-auto max-w-3xl px-3 pb-24 pt-4 sm:px-5">
                  {aboutBlock && <div className="mb-4">{aboutBlock}</div>}
                  <p className="mb-3 text-sm text-muted" data-testid="progress-line">{progressLine(progress)}</p>
                  <CardList cards={cards} kind={level === "stages" ? "stage" : "module"} hue={hue} onOpen={level === "stages" ? openStage : openModule}
                    needs={level === "modules" ? moduleNeeds(o, stage!, only) : undefined} onOpenNeed={openNeed} />
                </div>
              </div>
            )
          ) : loaded.isError ? (
            <div role="alert" className="m-6 rounded-lg border border-line bg-panel p-4"><p>{loaded.error.message}</p><button type="button" onClick={() => void loaded.refetch()} className="btn-secondary btn-sm mt-3">Try again</button></div>
          ) : !roadmap || !small ? (
            <p role="status" className="m-6 text-muted">Loading this stage…</p>
          ) : shown === "graph" ? (
            <GraphView key={`${theModule!.id}/${interview}`} roadmap={small} steps={steps} selected={concept?.slug ?? null} onSelect={select} onPrepareModule={built ? prepareModule : noPrepare} fromChat={chat} phone={phone} curated={built ? undefined : { hue: stageIndex + moduleIndex }} />
          ) : (
            <div className="relative h-full overflow-y-auto">
              <div className="mx-auto max-w-3xl px-3 pb-24 pt-4 sm:px-5">
                <p className="mb-3 text-sm text-muted" data-testid="progress-line">{small.concepts.filter((c) => done.has(c.id)).length} of {small.concepts.length} done here · {progressLine(progress)} in all</p>
                {signedOut && <p className="mb-3 text-sm text-muted">Ticks need an account: a box takes you to sign-in.</p>}
                {unprepared && <div className="mb-3"><ModulePrepare key={unprepared.moduleId} roadmapId={o.id} moduleId={unprepared.moduleId} title={unprepared.title} concepts={unprepared.concepts} /></div>}
                <ol className="space-y-3">
                  {steps.map((s, i) => {
                    const needs = awayLinks(view!, s.concept_slug, only).needs;
                    const full = small.concepts.find((c) => c.slug === s.concept_slug);
                    const extra = view!.extras[s.concept_slug];
                    return (
                      <StepCard key={s.concept_id} step={s} curated={!built} place={{ number: i + 1, of: steps.length }} priority={extra?.priority} description={full?.description} color={moduleColor(stageIndex + moduleIndex)} selected={place.concept === s.concept_slug} signedIn={signedIn} signInHref={signInHref}
                        done={done.has(s.concept_id)} onToggle={() => toggle(s.concept_id, !done.has(s.concept_id))} onShowInGraph={(slug) => go({ view: "graph", concept: slug }, "replace")}
                        after={full && (
                          <details className="mt-2 text-sm">
                            <summary className={summaryClass}>Why it matters, practice and interview questions</summary>
                            <ConceptText concept={full} />
                            <ConceptWork concept={full} practice={extra?.practice ?? []} />
                          </details>
                        )}>
                        {needs.length > 0 && (
                          <p className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-muted">Needs first:
                            {needs.map((a) => <button key={a.slug} type="button" onClick={() => openAway(a)} className="rounded-full border border-dashed border-line-strong px-2.5 py-1 text-left text-white hover:bg-panel2">{a.title}{a.where && <span className="text-muted"> ({a.where})</span>}</button>)}
                          </p>
                        )}
                      </StepCard>
                    );
                  })}
                </ol>
              </div>
            </div>
          )}
        </div>
        {level === "concepts" && shown === "graph" && concept && roadmap && view && (
          <NodePanel key={concept.slug} concept={concept} step={step} waitingModule={unprepared} roadmap={roadmap} phone={phone} onSelect={select} onClose={() => select(null)}
            plan={plan} curated={{ away: awayLinks(view, concept.slug, only), onOpen: openAway, shown: shownSlugs, extra: view.extras[concept.slug], generated: built, chat }} />
        )}
        {level === "concepts" && shown === "graph" && !concept && unprepared && prepareId === unprepared.moduleId && (
          <ModulePanel key={unprepared.moduleId} roadmapId={o.id} module={unprepared} phone={phone} readOnly={false} onClose={() => setPrepareId(null)} />
        )}
      </div>
    </div>
  );
}
