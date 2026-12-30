"use client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import { ApiError, setProgress } from "./api";
import { withDone } from "./progress";
import type { ProgressSummary, RoadmapView } from "./schemas";

type Tick = { conceptId: string; done: boolean };
export type ProgressCache<T> = { key: readonly unknown[]; apply: (data: T, conceptId: string, done: boolean) => T };

export function useProgress<T extends { progress: ProgressSummary } = RoadmapView>(roadmapId: string, cache?: ProgressCache<T>) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const roadmapKey = cache?.key ?? ["roadmap", roadmapId];
  const apply = cache?.apply ?? (withDone as unknown as ProgressCache<T>["apply"]);
  const mutationKey = ["progress", roadmapId];

  const mutation = useMutation({
    mutationKey,
    scope: { id: `progress-${roadmapId}` },
    mutationFn: ({ conceptId, done }: Tick) => setProgress(roadmapId, conceptId, done),
    onMutate: async ({ conceptId, done }) => {
      setError(null);
      await qc.cancelQueries({ queryKey: roadmapKey });                 // Prevent a refetch from overwriting the optimistic tick.
      qc.setQueryData<T>(roadmapKey, (old) => (old ? apply(old, conceptId, done) : old));
    },
    onError: (err, { conceptId, done }) => {
      qc.setQueryData<T>(roadmapKey, (old) => (old ? apply(old, conceptId, !done) : old));      // Roll back only this tick so other pending ticks survive.
      setError(err instanceof ApiError && err.status !== 0
        ? `Could not save your progress (${err.message}) The box is back as it was.`
        : "Could not save your progress. Check that the server is running and try again. The box is back as it was.");
      void qc.invalidateQueries({ queryKey: roadmapKey });
    },
    onSuccess: (saved) => {
      if (qc.isMutating({ mutationKey }) <= 1) qc.setQueryData<T>(roadmapKey, (old) => (old ? { ...old, progress: saved.progress } : old));
      void qc.invalidateQueries({ queryKey: ["roadmaps"] });
    },
  });

  const toggle = useCallback((conceptId: string, done: boolean) => mutation.mutate({ conceptId, done }), [mutation]);
  return { toggle, error, dismissError: () => setError(null) };
}
