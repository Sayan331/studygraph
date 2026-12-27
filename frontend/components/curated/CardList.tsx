"use client";
/**
 * CardList.tsx - the stage level and the module level of a curated roadmap as a list (the Path view, and the phone default).
 * Why: the same cards as the graph, one under another in study order, with the progress of each. A module also says what it needs first,
 * because the graph shows most of those links only while a card is pointed at, and a phone cannot point.
 */
import { doneLine, type Card, type ModuleNeed } from "@/lib/curated";
import { moduleColor } from "@/lib/theme";

type Props = {
  cards: Card[]; kind: "stage" | "module"; hue: (index: number) => number; onOpen: (id: string) => void;
  needs?: Map<string, ModuleNeed[]>; onOpenNeed?: (need: ModuleNeed) => void;
};

export function CardList({ cards, kind, hue, onOpen, needs, onOpenNeed }: Props) {
  return (
    <ol className="space-y-3" aria-label={`${kind === "stage" ? "Stages" : "Modules"} in study order`}>
      {cards.map((c) => (
        // The whole card opens: the button's ::after covers it. The "Needs first" buttons sit above that layer.
        <li key={c.id} className="relative rounded-3xl border-[0.8px] border-line bg-panel transition-colors hover:border-white/30 hover:bg-panel2">
          <button type="button" onClick={() => onOpen(c.id)} aria-label={[`Open ${kind} ${c.number}: ${c.title}`, c.detail, doneLine(c)].filter(Boolean).join(", ")}
            className="flex w-full items-center gap-3 p-4 text-left after:absolute after:inset-0 after:rounded-3xl focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:outline-white">
            <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full border-2 text-xs font-bold" style={{ borderColor: moduleColor(hue(c.number - 1), 70) }}>{c.number}</span>
            <span className="min-w-0 flex-1">
              <span className="block font-medium leading-tight">{c.title}</span>
              <span className="mt-0.5 block text-xs text-muted">{[c.detail, doneLine(c)].filter(Boolean).join(" · ")}</span>
              {c.total > 0 && <span aria-hidden className="mt-2 block h-1 overflow-hidden rounded-full bg-white/10"><span className="block h-full rounded-full" style={{ width: `${(c.done / c.total) * 100}%`, background: moduleColor(hue(c.number - 1), 62) }} /></span>}
            </span>
          </button>
          {!!needs?.get(c.id)?.length && (
            <p className="-mt-1 flex flex-wrap items-center gap-1.5 pb-3 pl-15 pr-4 text-xs text-muted">Needs first:
              {needs.get(c.id)!.map((n) => {
                const where = [n.where, n.listed ? "" : "not in Interview first"].filter(Boolean).join(", ");
                return <button key={n.moduleId} type="button" onClick={() => onOpenNeed?.(n)} className="relative z-10 rounded-full border border-dashed border-line-strong px-2.5 py-1 text-left text-white hover:bg-white/10">{n.title}{where && <span className="text-muted"> ({where})</span>}</button>;
              })}
            </p>
          )}
        </li>
      ))}
    </ol>
  );
}
