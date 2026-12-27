"use client";
/**
 * NewEntry.tsx - decides which "New roadmap" form is shown.
 * Why: the subject form is behind a server switch. Off (or not known): the topic form as before. An address with ?job= is the progress of a
 * planning job, which both forms share.
 */
import { useSearchParams } from "next/navigation";
import { NewRoadmap } from "./NewRoadmap";
import { SubjectPlanner } from "./SubjectPlanner";
import { useHealth } from "@/lib/health";

export function NewEntry() {
  const planning = useSearchParams().has("job");
  const health = useHealth();
  if (planning) return <NewRoadmap />;
  if (health.isLoading) return <p role="status" className="text-muted">Loading…</p>;
  return health.data?.subjects ? <SubjectPlanner /> : <NewRoadmap />;
}
