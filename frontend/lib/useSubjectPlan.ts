"use client";
/**
 * useSubjectPlan.ts - the subject form's record of one roadmap, asked again every two seconds while something is being built or written.
 * Why: stages fill one by one in the background. When the record changes (a stage became ready, notes arrived, a job ended), the screen's
 * other data is stale, so `onChange` is called once and the screen loads it again.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";
import { getSubjectPlan } from "./api";
import { isBuilding, type SubjectPlan } from "./subjects";

const busy = (plan: SubjectPlan) => isBuilding(plan) || Object.keys(plan.writing).length > 0;
const signature = (plan: SubjectPlan) =>
  JSON.stringify([plan.job?.id, plan.job?.status, plan.writing, plan.personal.state, plan.subjects.map((s) => [s.state, s.topics, s.written])]);

export function useSubjectPlan(roadmapId: string, enabled: boolean): { plan: SubjectPlan | null; refresh: () => void } {
  const qc = useQueryClient();
  const plan = useQuery({
    queryKey: ["plan", roadmapId], queryFn: () => getSubjectPlan(roadmapId), retry: false, enabled,
    refetchInterval: (q) => (q.state.data && busy(q.state.data) ? 2000 : false),
  }).data ?? null;
  const reload = useCallback(() => {
    for (const key of ["roadmap", "path", "stages", "stage"]) void qc.invalidateQueries({ queryKey: [key, roadmapId] });
    void qc.invalidateQueries({ queryKey: ["roadmaps"] });
  }, [qc, roadmapId]);
  const refresh = useCallback(() => { void qc.invalidateQueries({ queryKey: ["plan", roadmapId] }); reload(); }, [qc, roadmapId, reload]);

  const seen = useRef<string | null>(null);
  useEffect(() => {
    if (!plan) return;
    const now = signature(plan);
    if (seen.current !== null && seen.current !== now) reload();
    seen.current = now;
  }, [plan, reload]);

  return { plan, refresh };
}
