import { ExternalLink, File, FileText, Play, Sparkles } from "lucide-react";
import { clock, safeHref, youtubeUrl } from "@/lib/format";
import { noteBlocks, type NoteBlock } from "@/lib/notes";
import type { PathStep } from "@/lib/schemas";

export function WrittenText({ blocks, wrap = false }: { blocks: NoteBlock[]; wrap?: boolean }) {
  return (
    <div className="mt-1 space-y-2 break-words text-muted">
      {blocks.map((b, i) => b.kind === "list" ? (
        <ul key={i} className="space-y-1 pl-2">
          {b.items.map((item, n) => <li key={n} className="flex gap-2"><span className="min-w-4 shrink-0 text-right tabular-nums">{item.marker}</span><span className="min-w-0">{item.text}</span></li>)}
        </ul>
      ) : <p key={i} className={b.kind === "code" ? `${wrap ? "whitespace-pre-wrap" : "overflow-x-auto whitespace-pre"} rounded-lg bg-white/5 px-2 py-1.5 font-mono text-[12px]` : undefined}>{b.text}</p>)}
    </div>
  );
}

export function Resources({ step, compact = false, curated = false }: { step: PathStep; compact?: boolean; curated?: boolean }) {
  const chip = "inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-1 text-xs font-bold";
  return (
    <ul className="space-y-2" aria-label="Resources">
      {step.segments.map((g) => {
        const v = step.videos[g.youtube_id];
        return (
          <li key={g.ref} className="flex items-start gap-3 rounded-xl bg-panel2 p-3">
            <span className={`${chip} bg-accent text-white`}><Play size={12} aria-hidden />Video</span>
            <span className="min-w-0 text-sm leading-snug">
              <a className="font-semibold underline decoration-line underline-offset-2 hover:decoration-accent-text" href={youtubeUrl(g.youtube_id, g.start_s)} target="_blank" rel="noreferrer">
                {v?.title ?? g.youtube_id}<ExternalLink size={12} className="ml-1 inline" aria-label="opens YouTube in a new tab" />
              </a>
              <br /><span className="text-muted">{v?.channel_title ?? "YouTube"} · {g.whole ? `whole video, ${clock(g.end_s)}` : `${clock(g.start_s)}–${clock(g.end_s)}`}{g.role === "follow_up" ? " · follow-up" : ""}</span>
              {!compact && <><br /><span className="text-muted">{g.summary}</span></>}
            </span>
          </li>
        );
      })}
      {Array.from({ length: step.unavailable_videos }, (_, n) => (
        <li key={`gone-${n}`} className="flex items-start gap-3 rounded-xl border border-line p-3">
          <span className={`${chip} border border-line-strong text-muted`}><Play size={12} aria-hidden />Video</span>
          <span className="min-w-0 text-sm leading-snug text-muted">Video no longer available</span>
        </li>
      ))}
      {step.fallback.map((f) => {
        const href = safeHref(f.url);
        return f.kind === "article" ? (
          <li key={f.url || f.title} className="flex items-start gap-3 rounded-xl bg-panel2 p-3">
            <span className={`${chip} bg-white/10 text-white`}><FileText size={12} aria-hidden />Article</span>
            <span className="min-w-0 text-sm leading-snug">
              {href ? <a className="font-semibold underline decoration-line underline-offset-2 hover:decoration-accent-text" href={href} target="_blank" rel="noreferrer">{f.title}<ExternalLink size={12} className="ml-1 inline" aria-label="opens in a new tab" /></a> : <b>{f.title}</b>}
              {f.domain && <span className="ml-2 text-xs text-muted">{f.domain}</span>}
              {f.section && <><br /><span className="text-muted">Section: {f.section}</span></>}
              {!compact && <><br /><span className="text-muted">{f.summary}</span></>}
            </span>
          </li>
        ) : (
          <li key={`note-${f.title}`} className="flex items-start gap-3 rounded-xl border border-dashed border-line-strong p-3">
            <span className={`${chip} border border-dashed border-line-strong text-muted`}>{curated || f.source === "prepared" ? <File size={12} aria-hidden /> : <Sparkles size={12} aria-hidden />}Note</span>
            {curated || f.source === "prepared" ? <div className="min-w-0 text-sm leading-snug"><b>In short</b><WrittenText blocks={noteBlocks(f.summary)} /></div> : (
            <span className="min-w-0 text-sm leading-snug"><b>Written by StudyGraph</b> (not from a source)
              {!compact ? <><br /><span className="text-muted">{f.summary}</span></> : <><br /><span className="text-muted">No video found yet.</span></>}</span>)}
          </li>
        );
      })}
      {step.segments.length === 0 && step.fallback.length === 0 && step.unavailable_videos === 0 && <li className="rounded-xl border border-line p-3 text-sm text-muted">{curated ? "No video or article chosen for this one." : "Nothing prepared for this concept yet."}</li>}
    </ul>
  );
}
