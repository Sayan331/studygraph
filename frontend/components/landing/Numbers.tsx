"use client";
import { Reveal } from "./Reveal";
import { hoursMinutes, MEASURED, orderCheck, sampleRoadmap, segmentStats } from "@/lib/landing";
import { useSamplePath } from "@/lib/useSamplePath";

export function Numbers() {
  const s = segmentStats(useSamplePath().steps);
  const order = orderCheck();
  const minutes = s.segmentMinutes === 1 ? "1 minute" : `${s.segmentMinutes} minutes`;
  const concepts = s.concepts === 1 ? "1 concept" : `${s.concepts} concepts`;
  const videos = s.videos === 1 ? "1 video" : `${s.videos} videos`;
  const cards = [
    s.videoMinutes > 0 ? { big: `${s.percent}%`, label: "of the video is all you need to watch", text: `${minutes} of video for ${concepts}, cut from ${videos} totaling ${hoursMinutes(s.videoMinutes)}.`, source: "Computed from the sample roadmap on this page." }
      : { big: `${sampleRoadmap.concepts.length}`, label: "concepts in the sample roadmap", text: `The study path covers ${sampleRoadmap.modules.length} modules from Python fundamentals to RAG evaluation.`, source: "Computed from the sample roadmap on this page." },
    { big: `${order.broken}`, label: `of ${order.links} prerequisite links out of order`, text: "So you never meet a topic before the ones it builds on. Code works out the study order, not a model.", source: "Checked on the sample roadmap on this page." },
    { big: `${MEASURED.agents.value}`, label: "specialist agents", text: "Each does one job, from profiling you to reviewing the finished path.", source: MEASURED.agents.source },
    { big: `${MEASURED.repeatCredits.value}`, label: "credits on a repeat run", text: "Transcripts are cached and shared, so rebuilding a path costs no transcript credits.", source: MEASURED.repeatCredits.source },
  ];
  return (
    <section className="mx-auto max-w-6xl px-5 py-28 sm:px-8 sm:py-36" aria-labelledby="numbers-title">
      <Reveal className="text-center">
        <span className="pill">Real numbers</span>
        <h2 id="numbers-title" className="h2-display mx-auto mt-6 max-w-3xl">Measured on our own data</h2>
      </Reveal>
      <div className="mt-16 grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
        {cards.map((c, i) => (
          <Reveal key={i} delay={i * 0.07} className="card flex flex-col p-7">
            <p className="text-6xl font-normal tracking-[-0.05em]">{c.big}</p>
            <h3 className="mt-10 min-h-14 text-xl tracking-[-0.02em] lg:min-h-21">{c.label}</h3>
            <p className="mt-2 min-h-[5lh] flex-1 text-[15px] leading-relaxed text-muted sm:min-h-[4lh] lg:min-h-[5lh]">{c.text}</p>
            <p className="mt-6 border-t-[0.8px] border-line pt-4 text-xs leading-relaxed text-muted">Source: {c.source}</p>
          </Reveal>
        ))}
      </div>
    </section>
  );
}
