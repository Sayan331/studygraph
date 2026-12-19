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
    <div aria-hidden className="pointer-events-none rounded-3xl" style={{ width: data.width, height: data.height, background: `color-mix(in srgb, ${moduleColor(data.moduleIndex, 60, 70)} 4%, #18171d)`, border: "0.8px solid rgba(255,255,255,0.06)" }}>
    </div>
  );
}

/** The title is a separate, fully opaque node so the band can stay faint while the text stays readable. */
export type LaneTitleData = { title: string; moduleId: string; moduleIndex: number; waiting: boolean; onPrepare: (moduleId: string) => void };

/** An unprepared module also gets a "Prepare this module" button on its title (same estimate-then-start flow as the Path view). */
export function LaneTitleNode({ data }: NodeProps<Node<LaneTitleData, "laneTitle">>) {
  return (
    <div className="pointer-events-none flex items-center gap-3 whitespace-nowrap">
      <span aria-hidden className="text-[17px] font-medium tracking-[-0.01em]" style={{ color: moduleColor(data.moduleIndex, 78, 70) }}>{data.title}</span>
      {data.waiting && (
        <button type="button" onClick={() => data.onPrepare(data.moduleId)} aria-label={`Prepare this module: ${data.title}`}
          className="nodrag nopan pointer-events-auto rounded-full border border-line-strong bg-panel px-3 py-1 text-xs font-medium text-white transition-transform hover:scale-105 hover:bg-panel2">Prepare this module</button>
      )}
    </div>
  );
}
