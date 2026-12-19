/**
 * UnderTheHood.tsx - three short cards for engineers. Every claim here is something the code does today.
 * GITHUB_URL is a placeholder until the repository is public (the maintainer will supply the link).
 */
import { Reveal } from "./Reveal";
import { BUGS_LOGGED } from "@/lib/landing";

export const GITHUB_URL = "#hood";   // TODO: replace with the public GitHub repository link

const cards = [
  { title: "LLMs judge, code computes", text: "Models decide what is relevant. Counts, orders, budgets and limits are computed in Python, so a model never does the arithmetic or overspends a quota." },
  { title: "Transcript search by meaning", text: "Transcripts are cut into timestamped chunks and embedded with pgvector. A judge model and a scoring step then pick the segment that teaches the concept." },
  { title: "Bring your own key", text: "Gemini, Claude or ChatGPT. Your key stays in your browser and is sent only as a request header; the server never stores it. ChatGPT support is new and not yet checked with a real key." },
];

export function UnderTheHood() {
  return (
    <section id="hood" className="mx-auto max-w-6xl scroll-mt-20 px-5 pb-28 sm:px-8 sm:pb-36" aria-labelledby="hood-title">
      <Reveal className="text-center">
        <span className="pill">Under the hood</span>
        <h2 id="hood-title" className="h2-display mx-auto mt-6 max-w-3xl">Built to be read</h2>
        <p className="mx-auto mt-4 max-w-xl text-lg text-muted">A portfolio project, with {BUGS_LOGGED} bugs written up by cause, fix and lesson.</p>
      </Reveal>
      <div className="mt-16 grid gap-5 md:grid-cols-3">
        {cards.map((c, i) => (
          <Reveal key={c.title} delay={i * 0.07} className="card p-8">
            <h3 className="h3-display">{c.title}</h3><p className="mt-3 leading-relaxed text-muted">{c.text}</p>
          </Reveal>
        ))}
      </div>
      <Reveal className="mt-10 text-center"><a href={GITHUB_URL} className="btn-secondary">GitHub repository <span className="font-normal text-muted">(link coming soon)</span></a></Reveal>
    </section>
  );
}
