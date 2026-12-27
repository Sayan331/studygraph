"use client";
/**
 * NewEntry.tsx - decides which "New roadmap" form is shown, with the sentence above it.
 * Why: the subject form is behind a server switch. Off (or not known): the topic form as before. An address with ?job= is the progress of a
 * planning job, which both forms share.
 */
import { useSearchParams } from "next/navigation";
import { NewRoadmap } from "./NewRoadmap";
import { SubjectPlanner } from "./SubjectPlanner";
import { useHealth } from "@/lib/health";

const TOPIC_WORDS = "Tell us the topic and where you are starting from. We plan the concepts, then find the best video segments for each.";
const SUBJECT_WORDS = "Say what you are preparing for. We list the subjects, and you choose what to build.";

export function NewEntry() {
  const planning = useSearchParams().has("job");
  const health = useHealth();
  if (health.isLoading && !planning) return <p role="status" className="text-muted">Loading…</p>;
  const subjects = !planning && health.data?.subjects === true;
  return (
    <>
      <p className="mb-8 text-muted">{subjects ? SUBJECT_WORDS : TOPIC_WORDS}</p>
      {subjects ? <SubjectPlanner /> : <NewRoadmap />}
    </>
  );
}
