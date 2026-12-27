"use client";
/**
 * About.tsx - what stands above a curated roadmap (label, hours, sources) and above one stage (outcome, hours, project).
 * Why: the hours are computed by the server from the chosen videos and the practice minutes. The file also carries one estimate for the whole
 * roadmap with reading and revision in it; it is shown once, at the front, and never beside a stage, where the two numbers could disagree.
 * Sources and the project stay folded so the cards below are not pushed off the screen. Above a graph on a phone the whole block is folded to one
 * row (`folded`), or the graph would be left with half the screen.
 */
import { ExternalLink } from "lucide-react";
import { PracticeBody, summaryClass } from "./Practice";
import type { CuratedOverview, CuratedStage, StudyTime } from "@/lib/curated";
import { durationText, hoursFigure, safeHref, totalText } from "@/lib/format";

function Hours({ time, interview, project, estimate = null }: { time: StudyTime; interview: boolean; project: boolean; estimate?: number | null }) {
  const total = time.video_minutes + time.practice_minutes;
  const articles = time.articles ? ` Reading is not counted (${time.articles} article${time.articles === 1 ? "" : "s"}).` : "";
  const what = interview ? `the videos and practice of the Interview first concepts, stage project${project ? "" : "s"} not included` : `videos and practice, stage project${project ? "" : "s"} included`;
  return (
    <div className="mt-2 text-muted">
      <p data-testid="hours">About <b className="text-white">{totalText(total)}</b>: {what}.{articles}</p>
      {estimate !== null && <p data-testid="total-estimate">Estimate{interview ? " for the full roadmap" : ""}, with reading and revision: {hoursFigure(estimate)}.</p>}
    </div>
  );
}

const label = <span className="rounded-full border border-line-strong bg-white/5 px-3 py-1 text-xs font-medium">Curated roadmap</span>;

export function RoadmapAbout({ overview, interview, folded = false }: { overview: CuratedOverview; interview: boolean; folded?: boolean }) {
  const rest = (
    <>
      <Hours time={interview ? overview.interview_time : overview.time} estimate={overview.author_hours} interview={interview} project={false} />
      {(overview.sources.length > 0 || overview.sources_note) && (
        <details className="mt-1">
          <summary className={summaryClass}>Sources{overview.sources.length > 0 && ` (${overview.sources.length})`}</summary>
          {overview.sources_note && <p className="mt-1 whitespace-pre-line text-muted">{overview.sources_note}</p>}
          <ul className="mt-1 space-y-1 break-words">
            {overview.sources.map((s) => {
              const href = safeHref(s.url);
              return <li key={s.url}>{href ? <a className="underline decoration-line underline-offset-2 hover:decoration-accent-text" href={href} target="_blank" rel="noreferrer">{s.title}<ExternalLink size={12} className="ml-1 inline" aria-label="opens in a new tab" /></a> : s.title}</li>;
            })}
          </ul>
        </details>
      )}
    </>
  );
  return (
    <section aria-label="About this roadmap" className="text-sm leading-relaxed">
      {folded ? (
        <details>
          <summary className="cursor-pointer">{label} <span className="text-xs text-accent-text">Hours and sources</span></summary>
          {rest}
        </details>
      ) : (
        <>
          <p>{label}</p>
          {rest}
        </>
      )}
    </section>
  );
}

export function StageAbout({ stage, interview, folded = false }: { stage: CuratedStage; interview: boolean; folded?: boolean }) {
  const rest = (
    <>
      {stage.outcome && <p className="whitespace-pre-line">{stage.outcome}</p>}
      <Hours time={interview ? stage.interview_time : stage.time} interview={interview} project />
      {stage.project && (
        <details className="mt-1">
          <summary className={summaryClass}>Project: {stage.project.title} ({durationText(stage.project.minutes)})</summary>
          <div className="break-words pb-1"><PracticeBody item={stage.project} /></div>
        </details>
      )}
    </>
  );
  const time = interview ? stage.interview_time : stage.time;
  return (
    <section aria-label="About this stage" className="text-sm leading-relaxed">
      {folded ? (
        <details>
          <summary className={summaryClass}>About this stage: {totalText(time.video_minutes + time.practice_minutes)}{stage.project && ", project"}</summary>
          {rest}
        </details>
      ) : rest}
    </section>
  );
}
