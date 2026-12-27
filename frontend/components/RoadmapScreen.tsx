"use client";
/**
 * RoadmapScreen.tsx - the roadmap page: header, Graph / Path tabs, node panel. Graph is the desktop default, Path is the phone default.
 * Data: GET /roadmaps/{id} (concepts, edges) and GET /roadmaps/{id}/path (resources per concept); with the subject form switched on, also
 * GET /subjects/plans/{id} (how far the build is, why topics moved up). A roadmap of several subjects is sent on to the stage screens (/c/{id}).
 */
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { GraphView } from "./graph/GraphView";
import { ModulePanel } from "./ModulePanel";
import { NodePanel } from "./NodePanel";
import Link from "next/link";
import { AccessLink } from "./AccessLink";
import { PathView } from "./PathView";
import { PlanNotes } from "./PlanNotes";
import { RoadmapJob } from "./RoadmapJob";
import { SamplesBack } from "./SamplesBack";
import { signInPath } from "@/lib/auth";
import { useAuth } from "@/lib/authStore";
import { moduleStates } from "@/lib/modules";
import { ApiError, getPath, getRoadmap } from "@/lib/api";
import { useHealth } from "@/lib/health";
import { isBuilding, stagesOf } from "@/lib/subjects";
import { useSubjectPlan } from "@/lib/useSubjectPlan";
import { PHONE_QUERY, useMediaQuery } from "@/lib/useMediaQuery";

type Tab = "graph" | "path";

export function RoadmapScreen({ id }: { id: string }) {
  const phone = useMediaQuery(PHONE_QUERY);
  const signedOut = useAuth((s) => s.status === "signedOut");
  const [tab, setTab] = useState<Tab | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const roadmap = useQuery({ queryKey: ["roadmap", id], queryFn: () => getRoadmap(id) });
  const path = useQuery({ queryKey: ["path", id], queryFn: () => getPath(id) });
  const signedIn = useAuth((s) => s.status === "signedIn");
  const subjectsOn = useHealth().data?.subjects === true;
  const { plan, refresh } = useSubjectPlan(id, subjectsOn && signedIn && roadmap.data?.is_sample === false);
  const router = useRouter();
  const several = !!plan && (stagesOf(plan).length > 1 || plan.writer === "chat");     // the stage screens: they show practice and the pack
  useEffect(() => { if (several) router.replace(`/c/${id}`); }, [several, router, id]);
  const shown: Tab = tab ?? (phone ? "path" : "graph");
  const steps = useMemo(() => path.data?.steps ?? [], [path.data]);
  const [prepareId, setPrepareId] = useState<string | null>(null);
  const select = useCallback((slug: string | null) => { setSelected(slug); if (slug) setPrepareId(null); }, []);
  const prepareModule = useCallback((moduleId: string) => { setSelected(null); setPrepareId(moduleId); }, []);

  if (roadmap.isError) return <p role="alert" className="m-6 rounded-lg border border-line bg-panel p-4">{roadmap.error instanceof ApiError && roadmap.error.status === 404 ? "This roadmap does not exist (or is not yours)." : roadmap.error.message}</p>;
  if (!roadmap.data || phone === null || several) return <p role="status" className="m-6 text-muted">Loading roadmap…</p>;

  const r = roadmap.data;
  const concept = r.concepts.find((c) => c.slug === selected);
  const step = steps.find((s) => s.concept_slug === selected);
  const states = moduleStates(r, steps);
  const waiting = states.filter((m) => !m.prepared).length;
  const preparing = states.find((m) => m.moduleId === prepareId && !m.prepared);
  const conceptModule = concept ? states.find((m) => m.moduleId === concept.module_id && !m.prepared) : undefined;
  // Work in progress, or work that stopped, comes from the server, so it is found after closing the tab. A stopped module job is old news once the module is prepared.
  const latest = r.latest_job;
  // A build and its failures are said by the plan notes (with "Continue" and "Stop"), not by a second job box.
  const inNotes = !!plan && (latest?.kind === "build_stages" || latest?.kind === "write_notes");
  const job = latest && !inNotes && latest.status !== "done" && !(latest.status === "failed" && latest.module_id && states.some((m) => m.moduleId === latest.module_id && m.prepared)) ? latest : null;
  const notes = plan && <PlanNotes roadmapId={r.id} plan={plan} titles={Object.fromEntries(r.concepts.map((c) => [c.id, c.title]))} onStarted={refresh} />;
  if (plan && r.concepts.length === 0) return <div className="mx-auto max-w-xl px-4 py-8"><h1 className="mb-5 text-2xl font-normal tracking-[-0.03em]">{r.title}</h1>{notes}{!isBuilding(plan) && !plan.can_continue && <p className="mt-3 text-muted">This roadmap has no topics.</p>}</div>;
  if (job && job.kind === "generate" && r.concepts.length === 0) return <div className="mx-auto max-w-xl px-4 py-8"><h1 className="mb-5 text-2xl font-normal tracking-[-0.03em]">{r.title}</h1><RoadmapJob roadmap={r} job={job} full /></div>;
  const tabClass = (t: Tab) => `rounded-full px-4 py-1.5 text-sm ${shown === t ? "bg-white font-medium text-ink" : "text-muted hover:bg-panel2"}`;

  return (
    <div className="flex h-[calc(100dvh-56px)] flex-col">
      <div className="flex items-center gap-3 border-b border-line bg-panel px-4 py-2">
        {r.is_sample && <SamplesBack />}
        <div role="tablist" aria-label="View" className="flex gap-1">
          <button role="tab" type="button" aria-selected={shown === "graph"} className={tabClass("graph")} onClick={() => setTab("graph")}>Graph</button>
          <button role="tab" type="button" aria-selected={shown === "path"} className={tabClass("path")} onClick={() => setTab("path")}>Path</button>
        </div>
        <p className={`ml-auto min-w-0 truncate text-xs text-muted sm:text-sm ${r.is_sample ? "max-sm:hidden" : ""}`}>{r.is_sample ? "Sample (read-only) · " : ""}{r.title} · {r.concepts.length} concepts · {r.modules.length} modules{r.learner_profile?.total_hours ? ` · ${r.learner_profile.total_hours} h available` : ""}</p>
      </div>
      {job && <div className="max-h-[40dvh] shrink-0 overflow-y-auto border-b border-line bg-panel2 px-4 py-2"><RoadmapJob key={job.id} roadmap={r} job={job} /></div>}
      {notes}
      {r.is_sample && signedOut && (
        <p className="border-b border-line bg-panel2 px-4 py-1.5 text-sm text-muted">You are looking at the public sample. <Link className="underline hover:text-white" href={signInPath(`/r/${r.id}`)}>Sign in</Link> to save your progress on it. To build your own roadmap, <AccessLink />.</p>
      )}
      {shown === "graph" && waiting > 0 && !r.is_sample && (
        <p className="border-b border-line bg-panel2 px-4 py-1.5 text-sm text-muted">{waiting} module{waiting === 1 ? " is" : "s are"} not prepared yet. Use <b className="text-white">Prepare this module</b> on a module title (zoom in to see it), or open the <button type="button" onClick={() => setTab("path")} className="underline">Path</button> view.</p>
      )}
      <div className="flex min-h-0 flex-1">
        {/* The Path list scrolls in its own box, which must be `relative`: otherwise absolutely positioned things in the list make the whole page tall. */}
        <div className="relative min-w-0 flex-1" role="tabpanel">
          {shown === "graph"
            ? <GraphView roadmap={r} steps={steps} selected={selected} onSelect={select} onPrepareModule={prepareModule} phone={phone} />
            : <div className="relative h-full overflow-y-auto"><PathView roadmap={r} steps={steps} selected={selected} plan={plan} onShowInGraph={(slug) => { setSelected(slug); setTab("graph"); }} /></div>}
        </div>
        {shown === "graph" && concept && <NodePanel key={concept.slug} plan={plan} concept={concept} step={step} waitingModule={conceptModule} roadmap={r} phone={phone} onSelect={select} onClose={() => setSelected(null)} />}
        {shown === "graph" && !concept && preparing && <ModulePanel key={preparing.moduleId} roadmapId={r.id} module={preparing} phone={phone} readOnly={r.is_sample} onClose={() => setPrepareId(null)} />}
      </div>
    </div>
  );
}
