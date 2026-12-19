"use client";
/**
 * HowItWorks.tsx - the four-step bento grid. Every card shows a real piece of the product built from the bundled sample roadmap
 * (the graph component, the resource card with Karpathy's tokenizer segment, a path card), not a drawing.
 */
import { ReactFlowProvider } from "@xyflow/react";
import { useState, type ReactNode } from "react";
import { GraphView } from "../graph/GraphView";
import { Resources } from "../Resources";
import { Reveal } from "./Reveal";
import { clock } from "@/lib/format";
import { sampleRoadmap, samplePath, subRoadmap } from "@/lib/landing";
import { useMounted } from "@/lib/useMounted";

const noop = () => {};
const card = "flex flex-col overflow-hidden rounded-3xl border border-white/10 bg-gradient-to-b from-[#111a3d] to-[#0b1230] p-6";

function Card({ n, title, text, children, className = "" }: { n: number; title: string; text: string; children: ReactNode; className?: string }) {
  return (
    <Reveal className={`${card} ${className}`}>
      <p className="flex items-center gap-2 text-sm font-semibold text-[#9cc2ff]"><span className="grid size-6 place-items-center rounded-full border border-[#9cc2ff]/50 text-xs">{n}</span>Step {n}</p>
      <h3 className="mt-3 text-2xl font-bold">{title}</h3>
      <p className="mt-2 text-[#b9c4f0]">{text}</p>
      <div className="mt-5 flex-1">{children}</div>
    </Reveal>
  );
}

export function HowItWorks() {
  const mounted = useMounted();
  const [done, setDone] = useState(false);
  const firstModule = sampleRoadmap.modules.slice().sort((a, b) => a.position - b.position)[0]!;
  const sub = subRoadmap(sampleRoadmap, [firstModule.id]);
  const tokens = samplePath.steps[0]!;
  const primary = tokens.segments.find((g) => g.role === "primary")!;
  const video = tokens.videos[primary.youtube_id]!;
  const duration = video.duration_s ?? primary.end_s;
  const pct = ((primary.end_s - primary.start_s) / duration) * 100;
  const second = samplePath.steps[1]!;

  return (
    <section id="how" className="mx-auto max-w-6xl scroll-mt-20 px-4 py-20 sm:px-6" aria-labelledby="how-title">
      <Reveal><h2 id="how-title" className="max-w-2xl text-3xl font-bold sm:text-4xl">From a goal to the exact minutes, in four steps</h2>
        <p className="mt-3 max-w-2xl text-[#b9c4f0]">Everything below is a piece of the real product, built from the sample roadmap.</p></Reveal>
      <div className="mt-10 grid gap-5 lg:grid-cols-12">
        <Card n={1} title="Tell us your goal" text="A topic, your target role, hours per week and what you already know. Two quick follow-up questions only if something important is missing." className="lg:col-span-5">
          <div className="space-y-3 rounded-2xl border border-white/10 bg-[#0a0f1f] p-4 text-sm" aria-label="Example of the intake form">
            <div><p className="text-xs text-[#9aa6d6]">Topic</p><p className="mt-1 rounded-lg border border-white/10 bg-[#141d44] px-3 py-2">Retrieval-augmented generation (RAG)</p></div>
            <div className="flex gap-3"><div className="flex-1"><p className="text-xs text-[#9aa6d6]">Goal</p><p className="mt-1 rounded-lg border border-white/10 bg-[#141d44] px-3 py-2">Placement interview</p></div>
              <div className="w-28"><p className="text-xs text-[#9aa6d6]">Hours / week</p><p className="mt-1 rounded-lg border border-white/10 bg-[#141d44] px-3 py-2">10</p></div></div>
            <p className="text-xs text-[#9aa6d6]">Example input.</p>
          </div>
        </Card>
        <Card n={2} title="We map the concepts" text="An interview-ready graph of what to learn, with prerequisites, so nothing is missing and nothing is out of order." className="lg:col-span-7">
          <div className="h-56 overflow-hidden rounded-2xl border border-white/10 bg-[#0a0f1f] sm:h-64">
            {mounted ? <ReactFlowProvider><GraphView roadmap={sub} steps={samplePath.steps} selected={null} onSelect={noop} onPrepareModule={noop} phone={false} readOnly={{ highlight: "nlp-foundations.text-embeddings", fitSlugs: sub.concepts.map((c) => c.slug), padding: 0.2, maxZoom: 1 }} /></ReactFlowProvider> : null}
          </div>
        </Card>
        <Card n={3} title="We find the exact minutes" text="Not the whole video. The segment that teaches the concept, linked to the second it starts." className="lg:col-span-7">
          <Resources step={{ ...tokens, segments: [primary], fallback: [] }} />
          <div className="mt-4" aria-label={`The segment is ${Math.round(pct * 10) / 10} percent of a ${clock(duration)} video`}>
            <div className="relative h-2.5 rounded-full bg-[#1d2748]"><div className="absolute left-0 top-0 h-full rounded-full bg-accent shadow-[0_0_12px_rgba(106,166,255,.8)]" style={{ width: `${Math.max(pct, 1.2)}%` }} /></div>
            <p className="mt-2 text-sm text-[#9aa6d6]">{clock(primary.start_s)}–{clock(primary.end_s)} of a {clock(duration)} video</p>
          </div>
        </Card>
        <Card n={4} title="You follow the path" text="Concepts in study order, with the time each needs. Tick them off as you go." className="lg:col-span-5">
          <div className="rounded-2xl border border-white/10 bg-[#0a0f1f] p-4">
            <div className="flex items-center gap-3">
              <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full border-2 border-accent text-sm font-bold">2</span>
              <div className="min-w-0 flex-1"><p className="font-semibold leading-tight">{second.concept_title}</p><p className="text-xs text-[#9aa6d6]">{second.level} · est. {second.est_minutes} min · {Math.round(second.watch_minutes)} min of video</p></div>
              <input type="checkbox" checked={done} onChange={(e) => setDone(e.target.checked)} aria-label={`Mark ${second.concept_title} as done (demo)`} className="size-5 accent-[#6aa6ff]" />
            </div>
            <div className="mt-3"><Resources step={{ ...second, segments: second.segments.slice(0, 1), fallback: [] }} compact /></div>
          </div>
        </Card>
      </div>
    </section>
  );
}
