"use client";
/**
 * Hero.tsx - the landing hero: pill, headline, subcopy, two buttons, and the REAL graph component (read-only) on the bundled sample roadmap
 * with one prerequisite chain lit, inside a framed panel with a glowing arc behind it.
 * Choice (owner asked to say which): the live React Flow graph, fed from bundled sample data (lib/sample), not a screenshot. It needs no API call,
 * costs one small chunk, and shows exactly what the product draws. It mounts after hydration; until then the frame shows a placeholder of the same size.
 */
import Link from "next/link";
import { ReactFlowProvider } from "@xyflow/react";
import { SAMPLE_ROADMAP_ID } from "../Header";
import { GraphView } from "../graph/GraphView";
import { Reveal } from "./Reveal";
import { useMounted } from "@/lib/useMounted";
import { chainOf } from "@/lib/graphModel";
import { PHONE_QUERY, useMediaQuery } from "@/lib/useMediaQuery";
import { HERO_CONCEPT, sampleRoadmap, samplePath } from "@/lib/landing";

const noop = () => {};

export function Hero() {
  const ready = useMounted();
  const phone = useMediaQuery(PHONE_QUERY);
  // On a phone the whole chain would be unreadably small, so the picture fits the first four lit concepts only.
  const lit = chainOf(sampleRoadmap, HERO_CONCEPT);
  const phoneFit = sampleRoadmap.study_order.filter((s) => lit.has(s)).slice(0, 4);
  const concept = sampleRoadmap.concepts.find((c) => c.slug === HERO_CONCEPT);
  return (
    <section className="relative overflow-hidden pb-16 pt-14 sm:pt-20" aria-labelledby="hero-title">
      <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[760px]">
        <div className="absolute inset-0" style={{ background: "radial-gradient(60% 50% at 50% 0%, rgba(106,166,255,.30), transparent 70%)" }} />
        <div className="absolute left-1/2 top-[330px] h-[1100px] w-[1500px] -translate-x-1/2 rounded-[50%] border border-[#9cc2ff]/40"
          style={{ boxShadow: "0 -26px 110px 8px rgba(106,166,255,.38), inset 0 34px 90px rgba(106,166,255,.16)" }} />
      </div>
      <div className="relative mx-auto max-w-6xl px-4 text-center sm:px-6">
        <Reveal>
          <span className="inline-flex items-center gap-2 rounded-full border border-[#9cc2ff]/40 bg-[#9cc2ff]/10 px-3.5 py-1 text-sm text-[#cfe0ff]"><span aria-hidden className="size-1.5 rounded-full bg-[#9cc2ff]" />Stop tutorial hell</span>
          <h1 id="hero-title" className="mx-auto mt-6 max-w-4xl text-balance text-4xl font-bold leading-[1.08] tracking-tight sm:text-6xl">Learn exactly what interviewers ask, <span className="bg-gradient-to-r from-[#9cc2ff] to-[#c9a6ff] bg-clip-text text-transparent">minute by minute</span></h1>
          <p className="mx-auto mt-5 max-w-2xl text-lg text-[#b9c4f0]">Tell StudyGraph your topic. It maps the concepts you need, then finds the exact timestamped video segments that teach each one, in prerequisite order.</p>
          <div className="mt-8 flex flex-wrap justify-center gap-3">
            <Link href="/new" className="rounded-full bg-accent px-6 py-3 font-semibold text-black shadow-[0_0_30px_rgba(106,166,255,.45)] hover:brightness-110">Build your roadmap</Link>
            <Link href={`/r/${SAMPLE_ROADMAP_ID}`} className="rounded-full border border-white/20 px-6 py-3 font-semibold hover:bg-white/10">Try the sample</Link>
          </div>
        </Reveal>

        <Reveal delay={0.1} className="mx-auto mt-14 max-w-5xl">
          <figure>
            <div className="overflow-hidden rounded-2xl border border-white/15 bg-[#0a0f1f] shadow-[0_30px_90px_rgba(0,0,0,.55),0_0_0_1px_rgba(156,194,255,.12)]">
              <div className="flex items-center gap-2 border-b border-white/10 bg-[#0d1430] px-4 py-2.5 text-left text-xs text-[#9aa6d6]">
                <span aria-hidden className="flex gap-1.5"><i className="size-2.5 rounded-full bg-[#2a3770]" /><i className="size-2.5 rounded-full bg-[#2a3770]" /><i className="size-2.5 rounded-full bg-[#2a3770]" /></span>
                <span className="ml-2 truncate">Sample roadmap · {sampleRoadmap.title} · {sampleRoadmap.concepts.length} concepts</span>
              </div>
              <div className="h-[380px] sm:h-[440px] lg:h-[560px]">
                {ready && phone !== null ? <ReactFlowProvider><GraphView roadmap={sampleRoadmap} steps={samplePath.steps} selected={null} onSelect={noop} onPrepareModule={noop} phone={false} readOnly={{ highlight: HERO_CONCEPT, fitSlugs: phone ? phoneFit : undefined, padding: 0.1, shrink: phone ? 0.72 : 1, maxZoom: 1 }} /></ReactFlowProvider>
                  : <div className="grid h-full place-items-center text-sm text-muted" role="status">Loading the sample graph…</div>}
              </div>
            </div>
            <figcaption className="mt-3 text-sm text-[#9aa6d6]">The real sample roadmap. <b className="text-[#cfd8ff]">{concept?.title}</b> is selected: everything it depends on and unlocks stays lit, the rest fades.</figcaption>
          </figure>
        </Reveal>
      </div>
    </section>
  );
}
