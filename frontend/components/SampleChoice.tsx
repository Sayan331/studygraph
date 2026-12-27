"use client";
/**
 * SampleChoice.tsx - the two cards of the "Sample roadmaps" page: the curated roadmap first and larger, then the RAG sample.
 * Why: every number and name comes from data. The curated roadmap's from the public API (so its card shows only while it is public, and is right
 * after every new import), the RAG sample's from the copy of it that the home page draws from. The whole card opens its roadmap.
 */
import Link from "next/link";
import { CURATED_ROADMAP_ID, SAMPLE_ROADMAP_ID } from "./Header";
import { shortTitle } from "@/lib/curated";
import { sampleRoadmap } from "@/lib/landing";
import { moduleColor } from "@/lib/theme";
import { usePublicRoadmap } from "@/lib/usePublicRoadmap";

// The link is on the button, stretched over the card: one link per card, and a click anywhere on it works.
const card = "card relative transition-colors hover:border-line-strong";
const stretched = "after:absolute after:inset-0 after:rounded-[inherit] after:content-['']";

function CuratedChoice() {
  const { data: overview, isPending } = usePublicRoadmap();
  if (isPending) return <div role="status" className="card min-h-72 animate-pulse p-7 text-muted sm:p-12">Loading…</div>;
  if (!overview) return null;
  const concepts = overview.stages.flatMap((s) => s.modules).reduce((n, m) => n + m.concept_ids.length, 0);
  return (
    <article className={`${card} p-7 sm:p-12`} aria-labelledby="choice-curated">
      <span className="pill">Curated roadmap</span>
      <h2 id="choice-curated" className="mt-6 break-words text-4xl leading-[1.1] tracking-[-0.04em] sm:text-6xl">{shortTitle(overview.title)}</h2>
      <p className="mt-4 text-lg text-muted sm:text-xl">{overview.stages.length} stages · {concepts} concepts</p>
      <ol className="mt-8 hidden gap-x-8 gap-y-2 sm:grid sm:grid-cols-2" aria-label="Stages">
        {overview.stages.map((s, i) => (
          <li key={s.id} className="flex items-center gap-3 text-[15px]">
            <span aria-hidden className="grid size-6 shrink-0 place-items-center rounded-full border-2 text-[11px] font-bold" style={{ borderColor: moduleColor(i, 70) }}>{i + 1}</span>
            <span className="min-w-0 truncate" title={s.title}>{s.title}</span>
          </li>
        ))}
      </ol>
      <Link href={`/c/${CURATED_ROADMAP_ID}`} className={`btn-primary mt-9 ${stretched}`}>Open the roadmap</Link>
    </article>
  );
}

function SampleCard() {
  const name = sampleRoadmap.topics[0] ?? sampleRoadmap.title;
  return (
    <article className={`${card} p-7`} aria-labelledby="choice-sample">
      <span className="pill">Sample roadmap</span>
      <h2 id="choice-sample" className="mt-4 break-words text-3xl leading-[1.15] tracking-[-0.035em]">{name}</h2>
      <p className="mt-2 text-muted">{sampleRoadmap.concepts.length} concepts in {sampleRoadmap.modules.length} modules</p>
      <Link href={`/r/${SAMPLE_ROADMAP_ID}`} className={`btn-secondary mt-6 ${stretched}`}>Open the sample</Link>
    </article>
  );
}

export function SampleChoice() {
  return (
    <div className="space-y-6">
      <CuratedChoice />
      <SampleCard />
    </div>
  );
}
