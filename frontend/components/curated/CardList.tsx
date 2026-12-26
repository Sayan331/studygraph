"use client";
/**
 * CardList.tsx - the stage level and the module level of a curated roadmap as a list (the Path view, and the phone default).
 * Why: the same cards as the graph, one under another in study order, with the progress of each.
 */
import type { Card } from "@/lib/curated";
import { moduleColor } from "@/lib/theme";

type Props = { cards: Card[]; kind: "stage" | "module"; hue: (index: number) => number; onOpen: (id: string) => void };

export function CardList({ cards, kind, hue, onOpen }: Props) {
  return (
    <ol className="space-y-3" aria-label={`${kind === "stage" ? "Stages" : "Modules"} in study order`}>
      {cards.map((c, i) => (
        <li key={c.id}>
          <button type="button" onClick={() => onOpen(c.id)} aria-label={`Open ${kind} ${c.number}: ${c.title}, ${c.detail}, ${c.done} of ${c.total} done`}
            className="flex w-full items-center gap-3 rounded-3xl border-[0.8px] border-line bg-panel p-4 text-left transition-colors hover:border-white/30 hover:bg-panel2">
            <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full border-2 text-xs font-bold" style={{ borderColor: moduleColor(hue(i), 70) }}>{c.number}</span>
            <span className="min-w-0 flex-1">
              <span className="block font-medium leading-tight">{c.title}</span>
              <span className="mt-0.5 block text-xs text-muted">{c.detail} · {c.done} of {c.total} done</span>
              <span aria-hidden className="mt-2 block h-1 overflow-hidden rounded-full bg-white/10"><span className="block h-full rounded-full" style={{ width: `${c.total ? (c.done / c.total) * 100 : 0}%`, background: moduleColor(hue(i), 62) }} /></span>
            </span>
          </button>
        </li>
      ))}
    </ol>
  );
}
