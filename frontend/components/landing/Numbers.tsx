/**
 * Numbers.tsx - four real, measured figures. Rule: no invented statistics; every card says where its number comes from.
 * The segment-versus-video figures are computed from the bundled sample roadmap (lib/landing.ts), the rest are constants tied to a report.
 */
import { Reveal } from "./Reveal";
import { hoursMinutes, MEASURED, samplePath, segmentStats } from "@/lib/landing";

export function Numbers() {
  const s = segmentStats(samplePath.steps);
  const cards = [
    { big: `${s.percent}%`, label: "of the video you actually watch", text: `In the sample roadmap, ${s.concepts} concepts point to ${s.segmentMinutes} minutes of video cut from ${s.videos} videos that run ${hoursMinutes(s.videoMinutes)} in total.`, source: "Computed from the real sample roadmap shown on this page (primary segments against full video lengths)." },
    { big: `${MEASURED.planningSeconds.value} s`, label: "to plan a 31-concept roadmap", text: "A RAG roadmap with 7 modules and 36 prerequisite links, from one request, using 10 model calls.", source: MEASURED.planningSeconds.source },
    { big: `${MEASURED.agents.value}`, label: "specialist agents", text: "Each does one job: profile, research the market, plan, scout channels, judge segments, teach, fill gaps, review.", source: MEASURED.agents.source },
    { big: `${MEASURED.repeatCredits.value}`, label: "transcript credits on a repeat run", text: "Transcripts are cached and shared, so rebuilding a module's path costs no transcript credits.", source: MEASURED.repeatCredits.source },
  ];
  return (
    <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6" aria-labelledby="numbers-title">
      <Reveal><h2 id="numbers-title" className="max-w-2xl text-3xl font-bold sm:text-4xl">Real numbers, measured on our own data</h2>
        <p className="mt-3 max-w-2xl text-[#b9c4f0]">No made-up statistics. Each card says where its figure comes from.</p></Reveal>
      <div className="mt-10 grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
        {cards.map((c, i) => (
          <Reveal key={c.label} delay={i * 0.06} className="flex flex-col rounded-3xl border border-white/10 bg-gradient-to-b from-[#111a3d] to-[#0b1230] p-6">
            <p className="bg-gradient-to-r from-[#9cc2ff] to-[#c9a6ff] bg-clip-text text-5xl font-bold text-transparent">{c.big}</p>
            <h3 className="mt-2 font-semibold">{c.label}</h3>
            <p className="mt-2 flex-1 text-sm text-[#b9c4f0]">{c.text}</p>
            <p className="mt-4 border-t border-white/10 pt-3 text-xs leading-relaxed text-[#8793c4]"><b className="text-[#aab5e8]">Source:</b> {c.source}</p>
          </Reveal>
        ))}
      </div>
    </section>
  );
}
