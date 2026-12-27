"use client";
/**
 * CuratedCard.tsx - the home page's card for the curated roadmap. It appears only while the roadmap is public.
 * Why: the title, the counts and the stage names come from the API (none of the roadmap's content is stored in this code), so the card is right
 * after every new import and disappears as soon as the roadmap is made private.
 */
import Link from "next/link";
import { CURATED_ROADMAP_ID } from "../Header";
import { Reveal } from "./Reveal";
import { moduleColor } from "@/lib/theme";
import { usePublicRoadmap } from "@/lib/usePublicRoadmap";

export function CuratedCard() {
  const overview = usePublicRoadmap().data;
  if (!overview) return null;
  const modules = overview.stages.flatMap((s) => s.modules);
  const concepts = modules.reduce((n, m) => n + m.concept_ids.length, 0);
  return (
    <section className="mx-auto max-w-6xl px-5 pb-10 sm:px-8" aria-labelledby="curated-title">
      <Reveal className="card grid gap-10 p-7 sm:p-12 lg:grid-cols-[1.1fr_1fr] lg:items-center [&>*]:min-w-0">
        <div>
          <span className="pill">Curated roadmap</span>
          <h2 id="curated-title" className="mt-6 break-words text-3xl leading-[1.15] tracking-[-0.035em] sm:text-4xl">{overview.title}</h2>
          <p className="mt-4 max-w-md text-lg leading-relaxed text-muted">{overview.stages.length} stages, {modules.length} modules and {concepts} concepts, with practice and interview questions. Free to read.</p>
          <Link href={`/c/${CURATED_ROADMAP_ID}`} className="btn-primary mt-8">Open the roadmap</Link>
        </div>
        <ol className="grid gap-x-6 gap-y-2 sm:grid-cols-2 lg:grid-cols-1" aria-label="Stages in the curated roadmap">
          {overview.stages.map((s, i) => (
            <li key={s.id} className="flex items-center gap-3 text-[15px]">
              <span aria-hidden className="grid size-6 shrink-0 place-items-center rounded-full border-2 text-[11px] font-bold" style={{ borderColor: moduleColor(i, 70) }}>{i + 1}</span>
              <span className="min-w-0 truncate" title={s.title}>{s.title}</span>
            </li>
          ))}
        </ol>
      </Reveal>
    </section>
  );
}
