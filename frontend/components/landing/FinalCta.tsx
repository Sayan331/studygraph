/**
 * FinalCta.tsx - the closing call to action band with a soft glow.
 */
import Link from "next/link";
import { SAMPLE_ROADMAP_ID } from "../Header";
import { Reveal } from "./Reveal";

export function FinalCta() {
  return (
    <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6" aria-labelledby="cta-title">
      <Reveal className="relative overflow-hidden rounded-[2rem] border border-[#9cc2ff]/30 bg-[#0d1430] px-6 py-16 text-center sm:px-12">
        <div aria-hidden className="pointer-events-none absolute inset-0" style={{ background: "radial-gradient(70% 90% at 50% 110%, rgba(106,166,255,.45), transparent 70%)" }} />
        <div className="relative">
          <h2 id="cta-title" className="mx-auto max-w-2xl text-3xl font-bold sm:text-5xl">Your interview is coming. Study the minutes that matter.</h2>
          <p className="mx-auto mt-4 max-w-xl text-[#b9c4f0]">Free to try with a Gemini key. Your key never leaves your browser except as a request header.</p>
          <div className="mt-8 flex flex-wrap justify-center gap-3">
            <Link href="/new" className="rounded-full bg-accent px-6 py-3 font-semibold text-black shadow-[0_0_30px_rgba(106,166,255,.45)] hover:brightness-110">Build your roadmap</Link>
            <Link href={`/r/${SAMPLE_ROADMAP_ID}`} className="rounded-full border border-white/20 px-6 py-3 font-semibold hover:bg-white/10">Try the sample</Link>
          </div>
        </div>
      </Reveal>
    </section>
  );
}
