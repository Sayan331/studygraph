"use client";
/**
 * HowItWorks.tsx - the white rounded section: four calm bento cards with small, polished mockups and dark text. The mockups use real data from
 * the bundled sample roadmap (the Karpathy tokenizer segment, a real path step, one real module's graph).
 */
import { ReactFlowProvider } from "@xyflow/react";
import { Check, Play } from "lucide-react";
import { useState, type ReactNode } from "react";
import { GraphView } from "../graph/GraphView";
import { Reveal } from "./Reveal";
import { clock } from "@/lib/format";
import { featuredModule, sampleRoadmap, samplePath, subRoadmap } from "@/lib/landing";
import { useMounted } from "@/lib/useMounted";

const noop = () => {};

function Card({ n, title, text, children, className = "", delay = 0 }: { n: number; title: string; text: string; children: ReactNode; className?: string; delay?: number }) {
  return (
    <Reveal delay={delay} className={`flex flex-col rounded-[24px] border-[0.8px] border-black/10 bg-[#f6f5f9] p-7 sm:p-8 ${className}`}>
      <div className="flex-1">{children}</div>
      <p className="mt-8 text-sm font-medium text-accent">Step {n}</p>
      <h3 className="h3-display mt-1 text-ink">{title}</h3>
      <p className="mt-2 leading-relaxed text-[#4a4d5c]">{text}</p>
    </Reveal>
  );
}

export function HowItWorks() {
  const mounted = useMounted();
  const [done, setDone] = useState(true);
  const sub = subRoadmap(sampleRoadmap, [featuredModule().id]);
  const tokens = samplePath.steps.find((s) => s.concept_slug === "nlp-llm-foundations.text-preprocessing")!;
  const primary = tokens.segments.find((g) => g.role === "primary")!;
  const video = tokens.videos[primary.youtube_id]!;
  const duration = video.duration_s ?? primary.end_s;
  const pct = ((primary.end_s - primary.start_s) / duration) * 100;
  const second = samplePath.steps.find((s) => s.position === tokens.position + 1)!;
  const field = "rounded-xl border-[0.8px] border-black/10 bg-white px-3.5 py-2.5 text-ink";

  return (
    <section id="how" className="on-light scroll-mt-20 px-3 sm:px-4" aria-labelledby="how-title">
      <div className="mx-auto max-w-[1408px] rounded-[32px] bg-white px-5 py-20 text-ink sm:rounded-[40px] sm:px-8 sm:py-28">
        <Reveal className="mx-auto max-w-3xl text-center">
          <span className="pill border-accent/60 bg-transparent text-accent">How it works</span>
          <h2 id="how-title" className="h2-display mt-6 text-ink">From your goal to the exact minutes</h2>
          <p className="mx-auto mt-4 max-w-xl text-lg text-[#4a4d5c]">Four steps. Everything shown here comes from the real sample roadmap.</p>
        </Reveal>

        <div className="mx-auto mt-16 grid max-w-6xl gap-5 lg:grid-cols-12">
          <Card n={1} title="Tell us your goal" text="Topic, target role, hours a week and what you already know. A short follow-up only if something important is missing." className="lg:col-span-5">
            <div className="space-y-3 text-[15px]" aria-label="Example of the intake form">
              <div><p className="mb-1.5 text-xs text-[#6b6e7d]">Topic</p><p className={field}>Retrieval-augmented generation</p></div>
              <div className="grid grid-cols-[1fr_7rem] gap-3">
                <div><p className="mb-1.5 text-xs text-[#6b6e7d]">Goal</p><p className={field}>Placement interview</p></div>
                <div><p className="mb-1.5 text-xs text-[#6b6e7d]">Hours / week</p><p className={field}>10</p></div>
              </div>
            </div>
          </Card>
          <Card n={2} title="We map the concepts" text="An interview-ready graph of what to learn, with prerequisites, so nothing is missing and nothing comes too early." className="lg:col-span-7" delay={0.06}>
            <div className="h-56 overflow-hidden rounded-[18px] bg-bg sm:h-60">
              {mounted ? <ReactFlowProvider><GraphView roadmap={sub} steps={samplePath.steps} selected={null} onSelect={noop} onPrepareModule={noop} phone={false}
                readOnly={{ highlight: "nlp-llm-foundations.word-embeddings", fitSlugs: [`lane-${featuredModule().id}`], padding: 0.04, maxZoom: 1 }} /></ReactFlowProvider> : null}
            </div>
          </Card>
          <Card n={3} title="We find the exact minutes" text="Not the whole video: the part that teaches this concept, linked to the second it starts." className="lg:col-span-7">
            <div className="rounded-[18px] border-[0.8px] border-black/10 bg-white p-5">
              <div className="flex items-start gap-3">
                <span className="grid size-10 shrink-0 place-items-center rounded-full bg-accent text-white"><Play size={16} aria-hidden /></span>
                <div className="min-w-0"><p className="font-medium leading-snug">{video.title}</p><p className="text-sm text-[#6b6e7d]">{video.channel_title} · {clock(primary.start_s)}–{clock(primary.end_s)}</p></div>
              </div>
              <div className="mt-5" role="img" aria-label={`The segment is ${clock(primary.end_s - primary.start_s)} of a ${clock(duration)} video`}>
                <div className="relative h-2 rounded-full bg-[#ebe9f2]"><div className="absolute left-0 top-0 h-full rounded-full bg-accent" style={{ width: `${Math.max(pct, 1.5)}%` }} /></div>
                <div className="mt-2 flex justify-between text-xs text-[#6b6e7d]"><span>{clock(primary.start_s)}</span><span>{clock(duration)}</span></div>
              </div>
            </div>
          </Card>
          <Card n={4} title="You follow the path" text="Concepts in study order with the time each needs. Tick them off as you go." className="lg:col-span-5" delay={0.06}>
            <div className="rounded-[18px] border-[0.8px] border-black/10 bg-white p-5">
              <div className="flex items-center gap-3">
                <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full border-[1.5px] border-ink/70 text-sm font-medium">{second.position}</span>
                <div className="min-w-0 flex-1"><p className="font-medium leading-tight">{second.concept_title}</p><p className="text-xs text-[#6b6e7d]">est. {second.est_minutes} min · {Math.round(second.watch_minutes)} min of video</p></div>
                <button type="button" role="checkbox" aria-checked={done} onClick={() => setDone(!done)} aria-label={`Mark ${second.concept_title} as done (demo)`}
                  className={`grid size-7 place-items-center rounded-lg border-[1.5px] transition-colors ${done ? "border-accent bg-accent text-white" : "border-ink/30 bg-white"}`}>{done && <Check size={16} aria-hidden />}</button>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </section>
  );
}
