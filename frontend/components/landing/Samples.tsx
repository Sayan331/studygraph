"use client";
/**
 * Samples.tsx - a carousel of sample roadmaps. Only the RAG roadmap exists (it is real); the others say "coming soon". No testimonials, no quotes.
 */
import Link from "next/link";
import { useRef } from "react";
import { SAMPLE_ROADMAP_ID } from "../Header";
import { Reveal } from "./Reveal";
import { sampleRoadmap } from "@/lib/landing";
import { moduleColor } from "@/lib/theme";

const soon = [
  { title: "Database indexing", text: "B-trees, hash indexes, query plans." },
  { title: "Operating-system scheduling", text: "Processes, threads, schedulers." },
  { title: "Machine learning and AI", text: "A broad topic, for beginners." },
];

export function Samples() {
  const track = useRef<HTMLDivElement>(null);
  const scroll = (dir: number) => track.current?.scrollBy({ left: dir * 320, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  const modules = sampleRoadmap.modules.slice().sort((a, b) => a.position - b.position);
  const card = "flex w-[290px] shrink-0 snap-start flex-col rounded-3xl border p-6";
  return (
    <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6" aria-labelledby="samples-title">
      <Reveal className="flex flex-wrap items-end justify-between gap-4">
        <div><h2 id="samples-title" className="text-3xl font-bold sm:text-4xl">Sample roadmaps</h2><p className="mt-3 max-w-xl text-[#b9c4f0]">Open a finished roadmap and click around before you add your own key.</p></div>
        <div className="flex gap-2">
          <button type="button" onClick={() => scroll(-1)} aria-label="Previous samples" className="size-10 rounded-full border border-white/20 hover:bg-white/10">‹</button>
          <button type="button" onClick={() => scroll(1)} aria-label="Next samples" className="size-10 rounded-full border border-white/20 hover:bg-white/10">›</button>
        </div>
      </Reveal>
      <div ref={track} tabIndex={0} role="region" aria-label="Sample roadmaps, scrollable" className="mt-8 flex snap-x gap-5 overflow-x-auto pb-4">
        <Link href={`/r/${SAMPLE_ROADMAP_ID}`} className={`${card} border-[#9cc2ff]/40 bg-gradient-to-b from-[#16225a] to-[#0d1430] hover:border-[#9cc2ff]`}>
          <p className="text-xs font-semibold uppercase tracking-wider text-[#9cc2ff]">Ready to explore</p>
          <h3 className="mt-2 text-xl font-bold capitalize">{sampleRoadmap.title}</h3>
          <p className="mt-2 text-sm text-[#b9c4f0]">{sampleRoadmap.concepts.length} concepts in {modules.length} modules, with timestamped video segments for the first modules.</p>
          <div className="mt-5 flex flex-wrap gap-1.5" aria-hidden>{modules.map((m, i) => <span key={m.id} className="h-2.5 rounded-full" style={{ width: 10 + sampleRoadmap.concepts.filter((c) => c.module_id === m.id).length * 6, background: moduleColor(i, 62) }} />)}</div>
          <span className="mt-6 font-semibold text-accent">Open the roadmap →</span>
        </Link>
        {soon.map((s) => (
          <div key={s.title} className={`${card} border-dashed border-white/20 bg-white/[0.02]`}>
            <p className="text-xs font-semibold uppercase tracking-wider text-[#8793c4]">Coming soon</p>
            <h3 className="mt-2 text-xl font-bold">{s.title}</h3>
            <p className="mt-2 text-sm text-[#9aa6d6]">{s.text}</p>
          </div>
        ))}
      </div>
    </section>
  );
}
