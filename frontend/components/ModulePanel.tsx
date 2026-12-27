"use client";
/**
 * ModulePanel.tsx - the side panel (desktop) or bottom sheet (phone) opened by "Prepare this module" on a lane title in the graph.
 * It holds the same estimate-then-start card as the Path view (ModulePrepare), so the cost is always shown before anything starts.
 */
import { X } from "lucide-react";
import { ModulePrepare } from "./ModulePrepare";
import type { ModuleState } from "@/lib/modules";

type Props = { roadmapId: string; module: ModuleState; phone: boolean; readOnly: boolean; onClose: () => void };

export function ModulePanel({ roadmapId, module: m, phone, readOnly, onClose }: Props) {
  return (
    <aside aria-label={`Module: ${m.title}`} className={phone
      ? "fixed inset-x-0 bottom-0 z-30 max-h-[70dvh] overflow-y-auto rounded-t-2xl border-t border-line bg-panel px-4 pb-4 pt-3 shadow-[0_-12px_30px_rgba(0,0,0,.45)]"
      : "h-full w-[380px] shrink-0 overflow-y-auto border-l border-line bg-panel p-5"}>
      <div className="flex items-start justify-between gap-3">
        <div><p className="text-xs text-muted">Module · {m.concepts} concept{m.concepts === 1 ? "" : "s"}</p><h2 className="mt-1 text-2xl font-normal leading-tight tracking-[-0.03em]">{m.title}</h2></div>
        <button type="button" onClick={onClose} aria-label="Close details" className="rounded-full p-1.5 hover:bg-panel2"><X size={18} aria-hidden /></button>
      </div>
      <div className="mt-4"><ModulePrepare roadmapId={roadmapId} moduleId={m.moduleId} title={m.title} concepts={m.concepts} readOnly={readOnly} /></div>
    </aside>
  );
}
