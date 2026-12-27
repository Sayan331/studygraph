/**
 * FinalCta.tsx - the closing call to action: a plain card, large headline, one white button (no glow: the hero has the page's only glow).
 */
import Link from "next/link";
import { AccessLink } from "../AccessLink";
import { SAMPLE_ROADMAP_ID } from "../Header";
import { Reveal } from "./Reveal";

export function FinalCta() {
  return (
    <section className="mx-auto max-w-6xl px-5 pb-24 sm:px-8" aria-labelledby="cta-title">
      <Reveal className="card px-6 py-20 text-center sm:px-12 sm:py-28">
        <h2 id="cta-title" className="h2-display mx-auto max-w-3xl text-balance">Your interview is coming. Study the minutes that matter.</h2>
        <p className="mx-auto mt-5 max-w-lg text-lg text-muted">Reading is free. Building your own roadmap is invite-only for now: <AccessLink />.</p>
        <div className="mt-10 flex flex-wrap justify-center gap-3">
          <Link href="/new" className="btn-primary">Build your roadmap</Link>
          <Link href={`/r/${SAMPLE_ROADMAP_ID}`} className="btn-secondary">Try the sample</Link>
        </div>
      </Reveal>
    </section>
  );
}
