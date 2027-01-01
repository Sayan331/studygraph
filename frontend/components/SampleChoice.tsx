"use client";
import Link from "next/link";
import { CURATED_ROADMAP_ID, SAMPLE_ROADMAP_ID } from "./Header";
import { shortTitle } from "@/lib/curated";
import { sampleRoadmap } from "@/lib/landing";
import { moduleColor } from "@/lib/theme";
import { usePublicRoadmap } from "@/lib/usePublicRoadmap";

const stretched = "after:absolute after:inset-0 after:rounded-3xl after:content-['']";

type Choice = { id: string; label: string; title: string; counts: string; listName: string; items: { id: string; title: string }[]; href: string; action: string };

function ChoiceCard({ id, label, title, counts, listName, items, href, action }: Choice) {
  return (
    <article className="card relative p-7 transition-colors hover:border-line-strong sm:p-12" aria-labelledby={id}>
      <span className="pill">{label}</span>
      <h2 id={id} className="mt-6 break-words text-4xl leading-[1.1] tracking-[-0.04em] sm:text-6xl">{title}</h2>
      <p className="mt-4 text-lg text-muted sm:text-xl">{counts}</p>
      <ol className={`mt-8 gap-x-8 gap-y-2 sm:grid-cols-2 ${listName === "Modules" ? "grid" : "hidden sm:grid"}`} aria-label={listName}>
        {items.map((item, i) => (
          <li key={item.id} className="flex items-center gap-3 text-[15px]">
            <span aria-hidden className="grid size-6 shrink-0 place-items-center rounded-full border-2 text-[11px] font-bold" style={{ borderColor: moduleColor(i, 70) }}>{i + 1}</span>
            <span className="min-w-0 break-words">{item.title}</span>
          </li>
        ))}
      </ol>
      <Link href={href} className={`group mt-9 inline-flex ${stretched}`}>
        <span className="btn-primary relative z-10 group-focus-visible:rounded-lg">{action}</span>
      </Link>
    </article>
  );
}

function CuratedChoice() {
  const { data: overview, isPending } = usePublicRoadmap();
  if (isPending) return <div role="status" className="card min-h-72 animate-pulse p-7 text-muted sm:p-12">Loading…</div>;
  if (!overview) return null;
  const concepts = overview.stages.flatMap((s) => s.modules).reduce((n, m) => n + m.concept_ids.length, 0);
  return (
    <ChoiceCard id="choice-curated" label="Curated roadmap" title={shortTitle(overview.title)} counts={`${overview.stages.length} stages · ${concepts} concepts`}
      listName="Stages" items={overview.stages} href={`/c/${CURATED_ROADMAP_ID}`} action="Open the roadmap" />
  );
}

function SampleCard() {
  const modules = sampleRoadmap.modules.slice().sort((a, b) => a.position - b.position);
  return (
    <ChoiceCard id="choice-sample" label="Sample roadmap" title={sampleRoadmap.topics[0] ?? sampleRoadmap.title} counts={`${sampleRoadmap.concepts.length} concepts in ${modules.length} modules`}
      listName="Modules" items={modules} href={`/r/${SAMPLE_ROADMAP_ID}`} action="Open the sample" />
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
