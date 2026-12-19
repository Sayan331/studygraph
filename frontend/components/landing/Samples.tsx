/**
 * Samples.tsx - the sample roadmap card. Only the RAG roadmap exists (it is real); no testimonials, no quotes.
 */
import Link from "next/link";
import { SAMPLE_ROADMAP_ID } from "../Header";
import { Reveal } from "./Reveal";
import { sampleRoadmap } from "@/lib/landing";
import { moduleColor } from "@/lib/theme";

export function Samples() {
  const modules = sampleRoadmap.modules.slice().sort((a, b) => a.position - b.position);
  return (
    <section className="mx-auto max-w-6xl px-5 pb-28 sm:px-8 sm:pb-36" aria-labelledby="sample-title">
      <Reveal className="card grid gap-10 p-7 sm:p-12 lg:grid-cols-[1.1fr_1fr] lg:items-center [&>*]:min-w-0">
        <div>
          <span className="pill">Sample roadmap</span>
          <h2 id="sample-title" className="mt-6 break-words text-4xl leading-[1.15] tracking-[-0.035em] sm:text-5xl">{sampleRoadmap.title}</h2>
          <p className="mt-4 max-w-md text-lg leading-relaxed text-muted">{sampleRoadmap.concepts.length} concepts in {modules.length} modules. Open it and click around before you add your own key.</p>
          <Link href={`/r/${SAMPLE_ROADMAP_ID}`} className="btn-primary mt-8">Open the sample</Link>
        </div>
        <ol className="space-y-3" aria-label="Modules in the sample roadmap">
          {modules.map((m, i) => {
            const n = sampleRoadmap.concepts.filter((c) => c.module_id === m.id).length;
            return (
              <li key={m.id} className="flex items-center gap-4 text-[15px]">
                <span aria-hidden className="h-2 rounded-full" style={{ width: 12 + n * 10, background: moduleColor(i, 66) }} />
                <span className="truncate">{m.title}</span><span className="ml-auto shrink-0 text-sm text-muted">{n}</span>
              </li>
            );
          })}
        </ol>
      </Reveal>
    </section>
  );
}
