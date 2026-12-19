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
    <div aria-hidden className="pointer-events-none rounded-2xl" style={{ width: data.width, height: data.height, background: moduleColor(data.moduleIndex, 52, 45), opacity: 0.09 }}>
    </div>
  );
}

/** The title is a separate, fully opaque node so the band can stay faint while the text stays readable. */
export function LaneTitleNode({ data }: NodeProps<Node<{ title: string; moduleIndex: number }, "laneTitle">>) {
  return <div aria-hidden className="pointer-events-none whitespace-nowrap text-[17px] font-bold tracking-wide" style={{ color: moduleColor(data.moduleIndex, 74, 70) }}>{data.title}</div>;
}
