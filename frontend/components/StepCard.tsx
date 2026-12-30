"use client";
import { Check, LogIn, Network } from "lucide-react";
import Link from "next/link";
import { Resources } from "./Resources";
import type { PathStep } from "@/lib/schemas";

type Props = {
  step: PathStep; color: string; selected: boolean; signedIn: boolean; done: boolean; curated?: boolean;
  signInHref?: string;
  place?: { number: number; of: number };
  priority?: string | null;
  description?: string;
  onToggle: () => void; onShowInGraph: (slug: string) => void; children?: React.ReactNode;
  after?: React.ReactNode;
};

export function StepCard({ step: s, color, selected, signedIn, signInHref, done, curated = false, place, priority, description, onToggle, onShowInGraph, children, after }: Props) {
  return (
    <li className={`rounded-3xl border-[0.8px] bg-panel p-4 ${selected ? "border-white" : "border-line"}`}>
      <div className="flex items-center gap-3">
        <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full border-2 text-xs font-bold" style={{ borderColor: color }}>{place?.number ?? s.position}</span>
        <div className="min-w-0 flex-1 leading-tight">
          <h3 className="font-medium">{s.concept_title}</h3>
          <p className="text-xs text-muted">{place && `${place.number} of ${place.of} · `}{s.level}{priority && ` · priority: ${priority}`}{s.time_label && ` · ${s.time_label}`}</p>
          {!s.time_is_estimate && s.time_note && <p className="mt-0.5 text-[11px] text-muted">{s.time_note}</p>}
        </div>
        <button type="button" onClick={() => onShowInGraph(s.concept_slug)} aria-label={`Show ${s.concept_title} in the graph`} title="Show in graph" className="rounded-full p-2 text-muted hover:bg-panel2"><Network size={18} aria-hidden /></button>
        {signInHref ? (
          <Link href={signInHref} aria-label={`Sign in to mark ${s.concept_title} as done`} title="Sign in to save your progress" className="grid size-11 shrink-0 place-items-center sm:size-9">
            <span aria-hidden className="grid size-6 place-items-center rounded-lg border-[1.5px] border-dashed border-line-strong text-muted"><LogIn size={14} /></span>
          </Link>
        ) : (
        <label className={`relative grid size-11 shrink-0 place-items-center sm:size-9 ${signedIn ? "cursor-pointer" : "cursor-wait opacity-40"}`} title="Mark as done">
          {/* Keep a real checkbox for keyboard and screen-reader access. */}
          <input type="checkbox" className="peer sr-only" disabled={!signedIn} checked={done} onChange={onToggle} aria-label={`Mark ${s.concept_title} as done`} />
          <span aria-hidden className="grid size-6 place-items-center rounded-lg border-[1.5px] border-line-strong text-white transition-colors peer-checked:border-accent peer-checked:bg-accent peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-white peer-focus-visible:outline [&>svg]:opacity-0 peer-checked:[&>svg]:opacity-100"><Check size={16} strokeWidth={2.5} /></span>
        </label>
        )}
      </div>
      {description && <p className="mt-2.5 whitespace-pre-line break-words text-sm leading-relaxed">{description}</p>}
      {s.why_next && <p className="mt-2.5 text-[13px] text-muted">{s.why_next}</p>}
      {children}
      <div className="mt-3"><Resources step={s} compact curated={curated} /></div>
      {after}
    </li>
  );
}
