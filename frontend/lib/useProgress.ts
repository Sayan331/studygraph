"use client";
/**
 * useProgress.ts - ticking a concept done: instant on screen, saved on the server, undone with a clear message if saving fails.
 * Why:
 * - Optimistic: `onMutate` changes the cached roadmap straight away, so the box ticks without waiting for the network.
 * - In order: the mutation `scope` makes TanStack Query run this roadmap's saves one after another, so two quick taps on the same box can
 *   never arrive at the server in the wrong order.
 * - Honest: if a save fails, that ONE tick is reversed in the cache (not a whole snapshot, so other pending ticks survive), the server's truth is
 *   re-fetched, and `error` holds a sentence for the screen. A success replaces the guess with the server's own totals once no other save is pending.
 * The server is the source of truth: `roadmap.progress` always comes from GET /roadmaps/{id} or from a PUT answer.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import { ApiError, setProgress } from "./api";
import { withDone } from "./progress";
import type { RoadmapView } from "./schemas";

type Tick = { conceptId: string; done: boolean };

export function useProgress(roadmapId: string) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const roadmapKey = ["roadmap", roadmapId];
  const mutationKey = ["progress", roadmapId];

  const mutation = useMutation({
    mutationKey,
    scope: { id: `progress-${roadmapId}` },
    mutationFn: ({ conceptId, done }: Tick) => setProgress(roadmapId, conceptId, done),
    onMutate: async ({ conceptId, done }) => {
      setError(null);
      await qc.cancelQueries({ queryKey: roadmapKey });                 // a slow refetch must not overwrite the tick we are about to show
      qc.setQueryData<RoadmapView>(roadmapKey, (old) => (old ? withDone(old, conceptId, done) : old));
    },
    onError: (err, { conceptId, done }) => {
      qc.setQueryData<RoadmapView>(roadmapKey, (old) => (old ? withDone(old, conceptId, !done) : old));      // put just this tick back
      setError(err instanceof ApiError && err.status !== 0
        ? `Could not save your progress (${err.message}) The box is back as it was.`
        : "Could not save your progress. Check that the server is running and try again. The box is back as it was.");
      void qc.invalidateQueries({ queryKey: roadmapKey });
    },
    onSuccess: (saved) => {
      if (qc.isMutating({ mutationKey }) <= 1) qc.setQueryData<RoadmapView>(roadmapKey, (old) => (old ? { ...old, progress: saved.progress } : old));
      void qc.invalidateQueries({ queryKey: ["roadmaps"] });            // the "My roadmaps" percentages are now out of date
    },
  });

  const toggle = useCallback((conceptId: string, done: boolean) => mutation.mutate({ conceptId, done }), [mutation]);
  return { toggle, error, dismissError: () => setError(null) };
}
