"use client";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { JobProgress } from "./JobProgress";
import { continueBuild, prepareModule, regenerateNode } from "@/lib/api";
import { jobName, stepsFor } from "@/lib/jobs";
import type { LatestJob, RoadmapView } from "@/lib/schemas";
import { llmHeaders, useSettings } from "@/lib/settings";

export function RoadmapJob({ roadmap, job, full = false }: { roadmap: RoadmapView; job: LatestJob; full?: boolean }) {
  const qc = useQueryClient();
  const refresh = useCallback(() => {
    void qc.invalidateQueries({ queryKey: ["roadmap", roadmap.id] });
    void qc.invalidateQueries({ queryKey: ["path", roadmap.id] });
    void qc.invalidateQueries({ queryKey: ["plan", roadmap.id] });
    void qc.invalidateQueries({ queryKey: ["roadmaps"] });
  }, [qc, roadmap.id]);
  const name = job.concept_id ? roadmap.concepts.find((c) => c.id === job.concept_id)?.title : roadmap.modules.find((m) => m.id === job.module_id)?.title;
  const { concept_id: concept, module_id: module } = job;
  const headers = () => llmHeaders(useSettings.getState());
  const again = job.kind === "regenerate_node"
    ? (concept ? { label: "Try again", start: () => regenerateNode(concept, headers()) } : undefined)
    : job.kind === "build_stages" ? { label: "Continue", start: () => continueBuild(roadmap.id, headers()) }
    : job.kind !== "generate" && module ? { label: "Prepare again", start: () => prepareModule(roadmap.id, module, headers()) } : undefined;

  return <JobProgress jobId={job.id} steps={stepsFor(job.kind)} title={full ? undefined : jobName(job.kind, name)} onDone={refresh} onRetry={refresh} again={again} />;
}
