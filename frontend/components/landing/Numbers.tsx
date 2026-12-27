/**
 * Numbers.tsx - four real, measured figures. Rule: no invented statistics; every card says where its number comes from.
 * The segment-versus-video and study-order figures are computed from the bundled sample roadmap (lib/landing.ts); the rest are constants tied to a measured run.
 */
import { Reveal } from "./Reveal";
import { hoursMinutes, MEASURED, orderCheck, samplePath, segmentStats } from "@/lib/landing";

export function Numbers() {
  const s = segmentStats(samplePath.steps);
  const order = orderCheck();
  const cards = [
    { big: `${s.percent}%`, label: "of the video is all you need to watch", text: `${s.segmentMinutes} minutes of video for ${s.concepts} concepts, cut from ${s.videos} videos that run ${hoursMinutes(s.videoMinutes)}.`, source: "Computed from the sample roadmap on this page." },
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
          <Reveal key={c.label} delay={i * 0.07} className="card flex flex-col p-7">
            <p className="text-6xl font-normal tracking-[-0.05em]">{c.big}</p>
            <h3 className="mt-10 text-xl tracking-[-0.02em]">{c.label}</h3>
            <p className="mt-2 flex-1 text-[15px] leading-relaxed text-muted">{c.text}</p>
            <p className="mt-6 border-t-[0.8px] border-line pt-4 text-xs leading-relaxed text-muted">Source: {c.source}</p>
          </Reveal>
        ))}
      </div>
    </section>
  );
}
