"use client";
/**
 * LaneNode.tsx - the faint band behind one module's concepts, with the module title (A's lanes inside C's constellation).
 * Why: modules stay visible without drawing attention away from the concepts. It ignores the mouse so panning and clicking go through it.
 */
import type { Node, NodeProps } from "@xyflow/react";
import { moduleColor } from "@/lib/theme";

export type LaneNodeData = { title: string; moduleIndex: number; width: number; height: number };
export type LaneFlowNode = Node<LaneNodeData, "lane">;

export function LaneNode({ data }: NodeProps<LaneFlowNode>) {
  return (
    <div aria-hidden className="pointer-events-none rounded-3xl" style={{ width: data.width, height: data.height, background: `color-mix(in srgb, ${moduleColor(data.moduleIndex, 60, 70)} var(--lane-tint, 4%), var(--lane-base, #18171d))`, border: "0.8px solid var(--lane-line, rgba(255,255,255,0.06))" }}>
    </div>
  );
}

/** The title is a separate, fully opaque node so the band can stay faint while the text stays readable. */
export type LaneTitleData = { title: string; moduleId: string; moduleIndex: number; waiting: boolean; count: number; width: number; onPrepare: (moduleId: string) => void };

/** An unprepared module also gets a "Prepare this module" button on its title (same estimate-then-start flow as the Path view).
 * Zoomed far out, a large title with the concept count fades in over it and the small one (with its button) is hidden; see globals.css. */
export function LaneTitleNode({ data }: NodeProps<Node<LaneTitleData, "laneTitle">>) {
  return (
    <div className="pointer-events-none relative whitespace-nowrap">
      <div className="lane-title flex items-center gap-3">
      <span aria-hidden className="text-[17px] font-medium tracking-[-0.01em]" style={{ color: moduleColor(data.moduleIndex, 78, 70) }}>{data.title}</span>
      {data.waiting && (
        <button type="button" onClick={() => data.onPrepare(data.moduleId)} aria-label={`Prepare this module: ${data.title}`}
          className="nodrag nopan pointer-events-auto rounded-full border border-line-strong bg-panel px-3 py-1 text-xs font-medium text-white transition-transform hover:scale-105 hover:bg-panel2">Prepare this module</button>
      )}
      </div>
      <div className="lane-overview absolute left-0 top-0 flex gap-[0.3em] font-medium" style={{ maxWidth: data.width - 32, ["--room" as string]: `${data.width - 32}px`, color: moduleColor(data.moduleIndex, 82, 70) }}>
        <span className="truncate">{data.title}</span>
        <span className="shrink-0 text-muted">· {data.count} concept{data.count === 1 ? "" : "s"}</span>
      </div>
    </div>
  );
}
