"use client";
/**
 * RoadmapScreen.tsx - the roadmap page: header, Graph / Path tabs, node panel. Graph is the desktop default, Path is the phone default
 *. Data: GET /roadmaps/{id} (concepts, edges) and GET /roadmaps/{id}/path (resources per concept).
 */
import { useQuery } from "@tanstack/react-query";
import { useCallback, useMemo, useState } from "react";
import { GraphView } from "./graph/GraphView";
import { NodePanel } from "./NodePanel";
import { PathView } from "./PathView";
import { moduleStates } from "@/lib/modules";
import { ApiError, getPath, getRoadmap } from "@/lib/api";
import { PHONE_QUERY, useMediaQuery } from "@/lib/useMediaQuery";

type Tab = "graph" | "path";

export function RoadmapScreen({ id }: { id: string }) {
  const phone = useMediaQuery(PHONE_QUERY);
  const [tab, setTab] = useState<Tab | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const roadmap = useQuery({ queryKey: ["roadmap", id], queryFn: () => getRoadmap(id) });
  const path = useQuery({ queryKey: ["path", id], queryFn: () => getPath(id) });
  const shown: Tab = tab ?? (phone ? "path" : "graph");
  const steps = useMemo(() => path.data?.steps ?? [], [path.data]);
  const select = useCallback((slug: string | null) => setSelected(slug), []);

  if (roadmap.isError) return <p role="alert" className="m-6 rounded-lg border border-line bg-panel p-4">{roadmap.error instanceof ApiError && roadmap.error.status === 404 ? "This roadmap does not exist (or is not yours)." : roadmap.error.message}</p>;
  if (!roadmap.data || phone === null) return <p role="status" className="m-6 text-muted">Loading roadmap…</p>;

  const r = roadmap.data;
  const concept = r.concepts.find((c) => c.slug === selected);
  const step = steps.find((s) => s.concept_slug === selected);
  const waiting = moduleStates(r, steps).filter((m) => !m.prepared).length;
  const tabClass = (t: Tab) => `rounded-full px-4 py-1.5 text-sm ${shown === t ? "bg-[#223067] text-white" : "text-muted hover:bg-panel2"}`;

  return (
    <div className="flex h-[calc(100dvh-56px)] flex-col">
      <div className="flex items-center gap-3 border-b border-line bg-panel px-4 py-2">
        <div role="tablist" aria-label="View" className="flex gap-1">
          <button role="tab" type="button" aria-selected={shown === "graph"} className={tabClass("graph")} onClick={() => setTab("graph")}>Graph</button>
          <button role="tab" type="button" aria-selected={shown === "path"} className={tabClass("path")} onClick={() => setTab("path")}>Path</button>
        </div>
        <p className="ml-auto truncate text-xs text-muted sm:text-sm">{r.title} · {r.concepts.length} concepts · {r.modules.length} modules{r.learner_profile?.total_hours ? ` · ${r.learner_profile.total_hours} h available` : ""}</p>
      </div>
      <div className="flex min-h-0 flex-1">
        <div className="relative min-w-0 flex-1" role="tabpanel">
          {shown === "graph"
            ? <><GraphView roadmap={r} steps={steps} selected={selected} onSelect={select} phone={phone} />
              {waiting > 0 && <button type="button" onClick={() => setTab("path")} className="absolute left-1/2 top-3 z-20 -translate-x-1/2 rounded-full border border-[#6f7fc4] bg-panel px-4 py-1.5 text-sm shadow-lg">{waiting} module{waiting === 1 ? " is" : "s are"} not prepared yet: open Path to prepare {waiting === 1 ? "it" : "them"}</button>}</>
            : <div className="h-full overflow-y-auto"><PathView roadmap={r} steps={steps} selected={selected} onShowInGraph={(slug) => { setSelected(slug); setTab("graph"); }} /></div>}
        </div>
        {shown === "graph" && concept && <NodePanel key={concept.slug} concept={concept} step={step} roadmap={r} phone={phone} onSelect={select} onClose={() => setSelected(null)} />}
      </div>
    </div>
  );
}
