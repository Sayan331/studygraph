/**
 * UnderTheHood.tsx - four short cards for engineers. Every claim here is something the code or the repo does today.
 * GITHUB_URL is a placeholder until the repository is public (owner will supply the link).
 */
import { Reveal } from "./Reveal";
import { BUGS_LOGGED } from "@/lib/landing";

export const GITHUB_URL = "#hood";   // TODO: replace with the public GitHub repository link

const cards = [
  { title: "LLMs judge, code computes", text: "Models decide what is relevant. Counts, orders, budgets and limits are computed in Python, so a model never does your arithmetic or overspends a quota." },
  { title: "Transcript retrieval with pgvector", text: "Transcripts are cut into timestamped chunks and embedded. A concept finds its segment by meaning, then a judge model and a scoring step pick the best one." },
  { title: "Bring your own key", text: "Use your Gemini, Claude or ChatGPT API key. It stays in your browser and travels only as a request header; the server never stores it. (ChatGPT support is new and not yet checked with a real key.)" },
  { title: "A bug log you can read", text: `${BUGS_LOGGED} bugs written up with symptom, root cause, fix and lesson, because how a project fails says more than how it looks.` },
];

export function UnderTheHood() {
  return (
    <section id="hood" className="mx-auto max-w-6xl scroll-mt-20 px-4 py-16 sm:px-6" aria-labelledby="hood-title">
      <Reveal><h2 id="hood-title" className="max-w-2xl text-3xl font-bold sm:text-4xl">Under the hood</h2>
        <p className="mt-3 max-w-2xl text-[#b9c4f0]">Built as a portfolio project, so the engineering is meant to be read.</p></Reveal>
      <div className="mt-10 grid gap-5 sm:grid-cols-2">
        {cards.map((c, i) => (
          <Reveal key={c.title} delay={i * 0.05} className="rounded-3xl border border-white/10 bg-gradient-to-b from-[#111a3d] to-[#0b1230] p-6">
            <h3 className="text-lg font-bold">{c.title}</h3><p className="mt-2 text-[#b9c4f0]">{c.text}</p>
          </Reveal>
        ))}
      </div>
      <Reveal className="mt-6"><a href={GITHUB_URL} className="inline-flex items-center gap-2 rounded-full border border-white/20 px-5 py-2.5 text-sm font-semibold hover:bg-white/10">GitHub repository <span className="font-normal text-[#9aa6d6]">(link coming soon)</span></a></Reveal>
    </section>
  );
}
