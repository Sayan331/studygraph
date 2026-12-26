"use client";
/**
 * CuratedScreen.tsx - a curated roadmap: stages, then the modules of one stage, then the concepts of one module, each as a graph or a path.
 * Why: hundreds of concepts do not fit one screen. The overview is loaded once; a stage's concepts are loaded when that stage is opened.
 * Where you are is kept in the address (?stage=..&module=..), so the browser's Back button goes up a level and a link can point anywhere.
 */
import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef } from "react";
import { GraphView } from "../graph/GraphView";
import { NodePanel } from "../NodePanel";
import { StepCard } from "../StepCard";
import { CardGraph } from "./CardGraph";
import { CardList } from "./CardList";
import { ApiError, getStage, getStages } from "@/lib/api";
import { signInPath } from "@/lib/auth";
import { useAuth } from "@/lib/authStore";
import { awayLinks, moduleCards, moduleLinks, moduleNeeds, moduleRoadmap, placeQuery, readPlace, stageCards, stageLinks, tickOverview, withProgress, type AwayLink, type CuratedOverview, type ModuleNeed, type Place } from "@/lib/curated";
import { doneIdSet, progressLine } from "@/lib/progress";
import { moduleColor } from "@/lib/theme";
import { PHONE_QUERY, useMediaQuery } from "@/lib/useMediaQuery";
import { useProgress } from "@/lib/useProgress";

const noPrepare = () => {};           // a curated roadmap is never prepared

export function CuratedScreen({ id }: { id: string }) {
  const phone = useMediaQuery(PHONE_QUERY);
  const signedIn = useAuth((s) => s.status === "signedIn");
  const signedOut = useAuth((s) => s.status === "signedOut");
  const place = readPlace(useSearchParams());
  const overview = useQuery({ queryKey: ["stages", id], queryFn: () => getStages(id) });
  const stage = overview.data?.stages.find((s) => s.id === place.stage);
  const loaded = useQuery({ queryKey: ["stage", id, stage?.id], queryFn: () => getStage(id, stage!.id), enabled: !!stage });
  const { toggle, error, dismissError } = useProgress<CuratedOverview>(id, { key: ["stages", id], apply: tickOverview });
  const shown = place.view ?? (phone ? "path" : "graph");
  const theModule = stage?.modules.find((m) => m.id === place.module);
  const level = theModule ? "concepts" : stage ? "modules" : "stages";

  // Where you go is written into the address; Next.js re-renders from it. A new level is a new history entry, a tab or a concept is not.
  const go = useCallback((next: Partial<Place>, mode: "push" | "replace" = "push") => {
    const url = `${window.location.pathname}${placeQuery({ ...readPlace(new URLSearchParams(window.location.search)), ...next })}`;
    if (mode === "push") window.history.pushState(null, "", url); else window.history.replaceState(null, "", url);
  }, []);
  const openStage = useCallback((stageId: string) => go({ stage: stageId, module: null, concept: null }), [go]);
  const openModule = useCallback((moduleId: string) => go({ module: moduleId, concept: null }), [go]);
  const select = useCallback((slug: string | null) => go({ concept: slug }, "replace"), [go]);
  const openAway = useCallback((link: AwayLink) => go({ stage: link.stageId, module: link.moduleId, concept: link.slug }), [go]);
  const openNeed = useCallback((need: ModuleNeed) => go({ stage: need.stageId, module: need.moduleId, concept: null }), [go]);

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
  const small = useMemo(() => (roadmap && moduleId ? moduleRoadmap(roadmap, moduleId) : null), [roadmap, moduleId]);
  const steps = useMemo(() => view?.steps.filter((s) => s.module_id === moduleId) ?? [], [view, moduleId]);

  if (overview.isError) return <p role="alert" className="m-6 rounded-lg border border-line bg-panel p-4">{overview.error instanceof ApiError && overview.error.status === 404 ? "This roadmap does not exist (or is not yours)." : overview.error.message}</p>;
  if (!overview.data || phone === null) return <p role="status" className="m-6 text-muted">Loading roadmap…</p>;

  const o = overview.data;
  const stageIndex = stage ? o.stages.indexOf(stage) : -1;
  const moduleIndex = stage && theModule ? stage.modules.indexOf(theModule) : -1;
  const done = doneIdSet(o.progress);
  const concept = small?.concepts.find((c) => c.slug === place.concept);
  const step = steps.find((s) => s.concept_slug === place.concept);
  const cards = level === "stages" ? stageCards(o) : stage ? moduleCards(o, stage) : [];
  const links = level === "stages" ? stageLinks(o) : stage ? moduleLinks(o, stage) : [];
  const hue = level === "stages" ? (i: number) => i : (i: number) => stageIndex + i;
  const conceptCount = o.stages.reduce((n, s) => n + s.modules.reduce((m, x) => m + x.concept_ids.length, 0), 0);
  const tabClass = (t: "graph" | "path") => `rounded-full px-4 py-1.5 text-sm ${shown === t ? "bg-white font-medium text-ink" : "text-muted hover:bg-panel2"}`;
  const crumb = "rounded-full px-2 py-1 text-muted underline decoration-line underline-offset-2 hover:text-white";

  const levelTitle = theModule?.title ?? stage?.title ?? o.title;
  // the roadmap's title is shown once: as the heading on the front level, in the top bar below it
  const about = [o.is_sample ? "Sample (read-only)" : "", level === "stages" ? "" : o.title, `${conceptCount} concepts`, `${o.stages.length} stages`].filter(Boolean).join(" · ");
  const title = <h1 ref={heading} tabIndex={-1} className="min-w-0 px-2 py-1 text-sm font-medium outline-none">{levelTitle}</h1>;

  return (
    <div className="flex h-[calc(100dvh-56px)] flex-col">
      <div className="flex items-center gap-3 border-b border-line bg-panel px-4 py-2">
        <div role="tablist" aria-label="View" className="flex gap-1">
          <button role="tab" type="button" aria-selected={shown === "graph"} className={tabClass("graph")} onClick={() => go({ view: "graph" }, "replace")}>Graph</button>
          <button role="tab" type="button" aria-selected={shown === "path"} className={tabClass("path")} onClick={() => go({ view: "path" }, "replace")}>Path</button>
        </div>
        <p className="ml-auto truncate text-xs text-muted sm:text-sm">{about}</p>
      </div>
      <nav aria-label="Where you are" className="flex min-w-0 flex-wrap items-center gap-1 border-b border-line bg-panel px-2 py-1 text-sm">
        {level === "stages" ? title : (
          <>
            <button type="button" className={`${crumb} shrink-0`} onClick={() => go({ stage: null, module: null, concept: null })}>All stages</button>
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
      {o.is_sample && signedOut && (
        <p className="border-b border-line bg-panel2 px-4 py-1.5 text-sm text-muted">You are looking at a public roadmap. <Link className="underline hover:text-white" href={signInPath(`/c/${o.id}`)}>Sign in</Link> to save your progress on it.</p>
      )}
      {error && (
        <div role="alert" className="flex items-start gap-3 border-b border-bad/60 bg-bad/10 px-4 py-2 text-sm">
          <p className="flex-1">{error}</p>
          <button type="button" onClick={dismissError} className="rounded-full px-2 text-muted hover:text-white" aria-label="Dismiss this message">Dismiss</button>
        </div>
      )}
      <div className="flex min-h-0 flex-1">
        <div className="relative min-w-0 flex-1" role="tabpanel">
          {level !== "concepts" ? (
            shown === "graph"
              ? <CardGraph key={spot} cards={cards} links={links} kind={level === "stages" ? "stage" : "module"} hue={hue} phone={phone} onOpen={level === "stages" ? openStage : openModule} />
              : (
                <div className="relative h-full overflow-y-auto">
                  <div className="mx-auto max-w-3xl px-3 pb-24 pt-4 sm:px-5">
                    <p className="mb-3 text-sm text-muted" data-testid="progress-line">{progressLine(o.progress)}</p>
                    <CardList cards={cards} kind={level === "stages" ? "stage" : "module"} hue={hue} onOpen={level === "stages" ? openStage : openModule}
                      needs={level === "modules" ? moduleNeeds(o, stage!) : undefined} onOpenNeed={openNeed} />
                  </div>
                </div>
              )
          ) : loaded.isError ? (
            <div role="alert" className="m-6 rounded-lg border border-line bg-panel p-4"><p>{loaded.error.message}</p><button type="button" onClick={() => void loaded.refetch()} className="btn-secondary btn-sm mt-3">Try again</button></div>
          ) : !roadmap || !small ? (
            <p role="status" className="m-6 text-muted">Loading this stage…</p>
          ) : shown === "graph" ? (
            <GraphView key={theModule!.id} roadmap={small} steps={steps} selected={concept?.slug ?? null} onSelect={select} onPrepareModule={noPrepare} phone={phone} curated={{ hue: stageIndex + moduleIndex }} />
          ) : (
            <div className="relative h-full overflow-y-auto">
              <div className="mx-auto max-w-3xl px-3 pb-24 pt-4 sm:px-5">
                <p className="mb-3 text-sm text-muted" data-testid="progress-line">{small.concepts.filter((c) => done.has(c.id)).length} of {small.concepts.length} done here · {progressLine(o.progress)} in all</p>
                {signedOut && <p className="mb-3 text-sm text-muted">The boxes below are switched off while you are signed out.</p>}
                <ol className="space-y-3">
                  {[...steps].sort((a, b) => a.position - b.position).map((s, i) => {
                    const needs = awayLinks(view!, s.concept_slug).needs;
                    return (
                      <StepCard key={s.concept_id} step={s} curated place={{ number: i + 1, of: steps.length }} color={moduleColor(stageIndex + moduleIndex)} selected={place.concept === s.concept_slug} signedIn={signedIn}
                        done={done.has(s.concept_id)} onToggle={() => toggle(s.concept_id, !done.has(s.concept_id))} onShowInGraph={(slug) => go({ view: "graph", concept: slug }, "replace")}>
                        {needs.length > 0 && (
                          <p className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-muted">Needs first:
                            {needs.map((a) => <button key={a.slug} type="button" onClick={() => openAway(a)} className="rounded-full border border-dashed border-line-strong px-2.5 py-1 text-left text-white hover:bg-panel2">{a.title} <span className="text-muted">({a.where})</span></button>)}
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
          <NodePanel key={concept.slug} concept={concept} step={step} waitingModule={undefined} roadmap={roadmap} phone={phone} onSelect={select} onClose={() => select(null)}
            curated={{ away: awayLinks(view, concept.slug), onOpen: openAway }} />
        )}
      </div>
    </div>
  );
}
