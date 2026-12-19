"use client";
/**
 * Hero.tsx - dark hero: pill, a large thin headline in plain white, subcopy, a white primary and an outlined secondary button, then a framed,
 * readable picture of the graph zoomed on module 1 with one prerequisite chain lit. The one purple glow of the page sits behind this hero
 * (CSS radial gradients: a soft vertical beam plus a bright horizon arc behind the frame; no image files).
 * The picture is the real graph component in read-only mode, fed from the bundled sample (lib/sample): vector-sharp at any size and always
 * in step with how the app draws graphs. It mounts after hydration; the frame keeps its size meanwhile.
 */
import Link from "next/link";
import { ReactFlowProvider } from "@xyflow/react";
import { SAMPLE_ROADMAP_ID } from "../Header";
import { GraphView } from "../graph/GraphView";
import { Reveal } from "./Reveal";
import { firstModuleSlugs, HERO_CONCEPT, sampleRoadmap, samplePath } from "@/lib/landing";
import { useMounted } from "@/lib/useMounted";
import { PHONE_QUERY, useMediaQuery } from "@/lib/useMediaQuery";

const noop = () => {};

export function Hero() {
  const ready = useMounted();
  const phone = useMediaQuery(PHONE_QUERY);
  // Desktop fits the whole first module; a phone fits only the lit chain inside it, so labels stay readable.
  const fit = phone ? ["nlp-foundations.tokens-and-tokenization", "nlp-foundations.transformer-architecture", HERO_CONCEPT] : firstModuleSlugs();
  return (
    <section className="relative overflow-hidden pb-24 pt-16 sm:pt-24" aria-labelledby="hero-title">
      <div aria-hidden className="pointer-events-none absolute inset-0">
        <div className="absolute left-1/2 top-0 h-[900px] w-[720px] -translate-x-1/2" style={{ background: "radial-gradient(45% 60% at 50% 0%, rgba(107,76,235,.55), rgba(107,76,235,.18) 45%, transparent 75%)" }} />
        {/* The horizon arc: only the top of a wide ellipse shows (the wrapper clips it), fading out to the sides, behind the top half of the frame. */}
        <div className="absolute inset-x-0 top-[560px] h-[300px] overflow-hidden sm:top-[600px] sm:h-[340px]" style={{ maskImage: "linear-gradient(90deg, transparent, #000 22%, #000 78%, transparent)" }}>
          <div className="absolute left-1/2 top-0 h-[1100px] w-[1800px] -translate-x-1/2 rounded-[50%]"
            style={{ background: "radial-gradient(50% 50% at 50% 50%, #121116 92%, rgba(107,76,235,.6) 95.5%, rgba(205,193,255,.95) 96.6%, rgba(107,76,235,.4) 98%, transparent 100%)" }} />
        </div>
      </div>

      <div className="relative mx-auto max-w-6xl px-5 text-center sm:px-8">
        <Reveal>
          <span className="pill">Stop tutorial hell</span>
          <h1 id="hero-title" className="h1-display mx-auto mt-8 max-w-4xl text-balance">Learn exactly what interviewers ask, minute by minute</h1>
          <p className="mx-auto mt-6 max-w-xl text-lg leading-relaxed text-muted">Tell StudyGraph your topic. It maps the concepts you need and finds the exact video minutes that teach each one, in the order you should learn them.</p>
          <div className="mt-10 flex flex-wrap justify-center gap-3">
            <Link href="/new" className="btn-primary">Build your roadmap</Link>
            <Link href={`/r/${SAMPLE_ROADMAP_ID}`} className="btn-secondary">Try the sample</Link>
          </div>
        </Reveal>

        <Reveal delay={0.12} className="mx-auto mt-20 max-w-5xl">
          <figure>
            <div className="overflow-hidden rounded-[28px] border-[0.8px] border-white/20 bg-[#16141c] p-2 shadow-[0_40px_120px_rgba(0,0,0,.6)]">
              <div className="flex items-center gap-2 px-4 pb-2.5 pt-1.5 text-left text-xs text-muted">
                <span aria-hidden className="flex gap-1.5"><i className="size-2.5 rounded-full bg-white/15" /><i className="size-2.5 rounded-full bg-white/15" /><i className="size-2.5 rounded-full bg-white/15" /></span>
                <span className="ml-2 truncate">Sample roadmap · <span className="capitalize">{sampleRoadmap.title}</span></span>
              </div>
              <div className="h-[340px] overflow-hidden rounded-[22px] bg-bg sm:h-[460px] lg:h-[520px]">
                {ready && phone !== null ? <ReactFlowProvider><GraphView roadmap={sampleRoadmap} steps={samplePath.steps} selected={null} onSelect={noop} onPrepareModule={noop} phone={false}
                  readOnly={{ highlight: HERO_CONCEPT, fitSlugs: fit, padding: 0.1, shrink: phone ? 0.78 : 0.82, maxZoom: 1.35 }} /></ReactFlowProvider>
                  : <div className="grid h-full place-items-center text-sm text-muted" role="status">Loading the sample graph…</div>}
              </div>
            </div>
            <figcaption className="mt-5 text-sm text-muted">The real sample roadmap, first module. LLM Decoding Strategies is selected, so everything it builds on stays lit.</figcaption>
          </figure>
        </Reveal>
      </div>
    </section>
  );
}
