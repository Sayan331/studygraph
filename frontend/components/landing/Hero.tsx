"use client";
/**
 * Hero.tsx - dark hero: pill, a large thin headline in plain white, subcopy, a white primary and an outlined secondary button, then a framed,
 * readable picture of the graph zoomed on module 1 with one prerequisite chain lit. The one purple glow of the page sits behind this hero
 * (CSS radial gradients: a soft vertical beam plus a bright horizon arc behind the frame; no image files).
 * The picture is the real graph component in read-only mode, fed from the bundled sample (lib/sample): vector-sharp at any size and always
 * in step with how the app draws graphs. It mounts after hydration; the frame keeps its size meanwhile.
 * The buttons depend on whether the curated roadmap is public (lib/usePublicRoadmap.ts): then it is the main one and the RAG sample the second.
 * While that is being asked a shape that is not a button holds the place, so no button ever leads nowhere.
 */
import Link from "next/link";
import { ReactFlowProvider } from "@xyflow/react";
import { AccessLink } from "../AccessLink";
import { CURATED_ROADMAP_ID, SAMPLE_ROADMAP_ID } from "../Header";
import { GraphView } from "../graph/GraphView";
import { Reveal } from "./Reveal";
import { useAuth } from "@/lib/authStore";
import { shortTitle } from "@/lib/curated";
import { heroPicture, sampleRoadmap, samplePath } from "@/lib/landing";
import { useMounted } from "@/lib/useMounted";
import { PHONE_QUERY, useMediaQuery } from "@/lib/useMediaQuery";
import { usePublicRoadmap } from "@/lib/usePublicRoadmap";

const noop = () => {};

export function Hero() {
  const ready = useMounted();
  const phone = useMediaQuery(PHONE_QUERY);
  const pic = heroPicture(phone === true);
  const curated = usePublicRoadmap();
  const signedOut = useAuth((s) => s.status === "signedOut");
  return (
    <section className="relative overflow-hidden pb-24 pt-10 sm:pt-12" aria-labelledby="hero-title">
      <div aria-hidden className="pointer-events-none absolute inset-0">
        <div className="absolute left-1/2 top-0 h-[900px] w-[720px] -translate-x-1/2" style={{ background: "radial-gradient(45% 60% at 50% 0%, rgba(107,76,235,.55), rgba(107,76,235,.18) 45%, transparent 75%)" }} />
      </div>

      <div className="relative mx-auto max-w-6xl px-5 text-center sm:px-8">
        <Reveal>
          <span className="pill">Stop tutorial hell</span>
          <h1 id="hero-title" className="h1-display mx-auto mt-6 max-w-4xl text-balance">Learn exactly what interviewers ask, minute by minute</h1>
          <p className="mx-auto mt-6 max-w-xl text-lg leading-relaxed text-muted">StudyGraph turns a topic into the concepts an interview expects, in the order to learn them, with the video minutes that teach each one.</p>
          <div className="mt-8 flex flex-wrap justify-center gap-3" data-testid="hero-actions">
            {curated.isPending ? <span aria-hidden className="btn-primary w-64 animate-pulse opacity-20">&nbsp;</span>
              : curated.data ? <Link href={`/c/${CURATED_ROADMAP_ID}`} className="btn-primary">Open the {shortTitle(curated.data.title)} roadmap</Link>
              : <Link href="/new" className="btn-primary">Build your roadmap</Link>}
            <Link href={`/r/${SAMPLE_ROADMAP_ID}`} className="btn-secondary">{curated.data ? "Try the RAG sample" : "Try the sample"}</Link>
          </div>
          {signedOut && (
            <p className="mx-auto mt-4 max-w-md text-sm text-muted">No account needed to read. <Link className="underline hover:text-white" href="/sign-in">Sign in</Link> to save your ticks. Building your own roadmap is invite-only: <AccessLink />.</p>
          )}
        </Reveal>

        <div className="relative mx-auto mt-12 max-w-5xl sm:mt-14">
        {/* The horizon arc is attached to the frame: only the top of a wide ellipse shows (the wrapper clips it), fading out to the sides, and its
            peak sits just above the frame's top edge, so the frame peeks in under the arc on the first screen at any size. */}
        <div aria-hidden className="pointer-events-none absolute -top-6 left-1/2 h-[340px] w-screen -translate-x-1/2 overflow-hidden" style={{ maskImage: "linear-gradient(90deg, transparent, #000 22%, #000 78%, transparent)" }}>
          <div className="absolute left-1/2 top-0 h-[1100px] w-[1800px] -translate-x-1/2 rounded-[50%]"
            style={{ background: "radial-gradient(50% 50% at 50% 50%, #121116 92%, rgba(107,76,235,.6) 95.5%, rgba(205,193,255,.95) 96.6%, rgba(107,76,235,.4) 98%, transparent 100%)" }} />
        </div>
        <Reveal delay={0.12} eager className="relative">
          <figure>
            <div className="overflow-hidden rounded-[28px] border-[0.8px] border-white/20 bg-[#16141c] p-2 shadow-[0_40px_120px_rgba(0,0,0,.6)]">
              <div className="flex items-center gap-2 px-4 pb-2.5 pt-1.5 text-left text-xs text-muted">
                <span aria-hidden className="flex gap-1.5"><i className="size-2.5 rounded-full bg-white/15" /><i className="size-2.5 rounded-full bg-white/15" /><i className="size-2.5 rounded-full bg-white/15" /></span>
                <span className="ml-2 truncate">Sample roadmap · <span className="capitalize">{sampleRoadmap.title}</span></span>
              </div>
              <div className="h-[250px] overflow-hidden rounded-[22px] bg-bg sm:h-[380px] lg:h-[420px]">
                {ready && phone !== null ? <ReactFlowProvider><GraphView roadmap={pic.roadmap} steps={samplePath.steps} selected={null} onSelect={noop} onPrepareModule={noop} phone={false}
                  readOnly={{ highlight: pic.highlight, fitSlugs: pic.fit, padding: 0.04, shrink: 0.94, maxZoom: 1.4 }} /></ReactFlowProvider>
                  : <div className="grid h-full place-items-center text-sm text-muted" role="status">Loading the sample graph…</div>}
              </div>
            </div>
            <figcaption className="mt-5 text-sm text-muted">{pic.caption}</figcaption>
          </figure>
        </Reveal>
        </div>
      </div>
    </section>
  );
}
