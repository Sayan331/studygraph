"use client";
/**
 * ConceptNode.tsx - one concept in the graph: a circle (size = level, colour = module) with a two-line label below.
 * Status never relies on colour alone: filled = has video, half-filled = articles only, dashed ring = only a StudyGraph note, thin hollow ring = not
 * prepared yet. A concept the learner marked done also gets a small purple badge with a check mark at the top-right of its circle (a shape,
 * not just a colour, and it is in the button's spoken label). The circle is a real <button> (keyboard-focusable, Enter/Space selects, full title on hover). Labels have a dark halo so
 * edges never make them unreadable.
 * Zoomed far out the labels are hidden (see .concept-label in globals.css); a pointed, focused or selected concept keeps its own, enlarged.
 */
import { Handle, Position, useReactFlow, type Node, type NodeProps } from "@xyflow/react";
import { memo, useId } from "react";
import type { ConceptStatus } from "@/lib/graphModel";
import { wrapTitle } from "@/lib/graphModel";
import { CHAIN, DONE_BADGE, moduleColor, NODE_EMPTY } from "@/lib/theme";

export type ConceptNodeData = {
  slug: string; title: string; level: string; time: string; radius: number; moduleIndex: number; status: ConceptStatus;
  selected: boolean; dimmed: boolean; inChain: boolean; done: boolean; readOnly?: boolean; curated?: boolean; onSelect: (slug: string) => void; onPoint: (slug: string | null) => void;
};
export type ConceptFlowNode = Node<ConceptNodeData, "concept">;

const STATUS_WORD: Record<ConceptStatus, string> = { video: "has video", article: "articles only", note: "written note only", pending: "not prepared yet" };
/** A curated roadmap is never "prepared": a concept without resources simply has none chosen. */
const statusWord = (status: ConceptStatus, curated?: boolean) => (curated && status === "pending" ? "nothing chosen" : STATUS_WORD[status]);

function ConceptNodeImpl({ data, positionAbsoluteX, positionAbsoluteY }: NodeProps<ConceptFlowNode>) {
  const d = data;
  const gid = useId();
  const rf = useReactFlow();
  const size = d.radius * 2;
  const color = moduleColor(d.moduleIndex, 62), ring = moduleColor(d.moduleIndex, 74);
  const fill = d.status === "video" ? color : d.status === "article" ? `url(#${gid})` : d.status === "note" ? NODE_EMPTY : "transparent";
  const lines = wrapTitle(d.title);
  const label = `${d.title}, ${d.level}${d.time ? `, ${d.time}` : ""}, ${statusWord(d.status, d.curated)}${d.done ? ", marked done" : ""}`;

  return (
    <div style={{ width: size, height: size, opacity: d.dimmed ? 0.4 : 1 }} className={`concept relative transition-opacity ${d.selected ? "concept-selected" : ""}`}
      // on movement, not on entering: opening the panel slides the graph under a still mouse, which must not change what is lit
      onPointerMove={(e) => { if (e.pointerType === "mouse") d.onPoint(d.slug); }} onPointerLeave={() => d.onPoint(null)}>
      <Handle type="target" position={Position.Left} className="!size-1 !border-0 !bg-transparent" isConnectable={false} />
      <Handle type="source" position={Position.Right} className="!size-1 !border-0 !bg-transparent" isConnectable={false} />
      <button type="button" aria-label={label} aria-pressed={d.selected} title={label} tabIndex={d.readOnly ? -1 : 0} aria-hidden={d.readOnly || undefined} style={{ width: size, height: size, ...(d.readOnly ? { pointerEvents: "none" as const } : {}) }}
        onClick={() => d.onSelect(d.slug)}
        onFocus={(e) => {
          if (!e.currentTarget.matches(":focus-visible")) return;       // a mouse click or a tap: selecting handles it
          d.onPoint(d.slug);
          // Move only if the concept is off screen: a fitted graph must stay where it is.
          const at = e.currentTarget.getBoundingClientRect(), view = e.currentTarget.closest(".react-flow")?.getBoundingClientRect();
          if (view && at.left >= view.left && at.right <= view.right && at.top >= view.top && at.bottom <= view.bottom) return;
          void rf.setCenter(positionAbsoluteX + d.radius, positionAbsoluteY + d.radius, { zoom: rf.getZoom(), duration: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 200 });
        }}
        onBlur={() => d.onPoint(null)}
        className="block rounded-full">
        <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden style={{ overflow: "visible", filter: d.inChain ? `drop-shadow(0 0 7px ${CHAIN.glow})` : undefined }}>
          <defs><linearGradient id={gid} x1="0" x2="1" y1="0" y2="0"><stop offset="0.5" stopColor={color} /><stop offset="0.5" stopColor={NODE_EMPTY} /></linearGradient></defs>
          {d.selected && <circle cx={d.radius} cy={d.radius} r={d.radius + 6} fill="none" stroke="#fff" strokeWidth={2.5} />}
          <circle cx={d.radius} cy={d.radius} r={d.radius - 1} fill={fill} stroke={ring} strokeWidth={d.status === "pending" ? 1 : d.inChain ? 2.6 : 1.8} strokeDasharray={d.status === "note" ? "4 3" : undefined} />
          {d.done && (
            <g data-done-badge transform={`translate(${d.radius * 1.72} ${d.radius * 0.28})`}>
              <circle r={8.5} fill={DONE_BADGE} stroke="var(--halo)" strokeWidth={2} />
              <path d="M-3.6 0.2 L-1.1 2.8 L3.8 -2.6" fill="none" stroke="#fff" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
            </g>
          )}
        </svg>
      </button>
      <span aria-hidden className="concept-label pointer-events-none absolute left-1/2 text-center text-[13px] font-semibold leading-4"
        style={{ top: size + 5, width: 190, color: d.selected ? "#fff" : "#ececf1", paintOrder: "stroke fill", WebkitTextStroke: "4px var(--halo)" }}>
        {lines.map((l) => <span key={l} className="block">{l}</span>)}
      </span>
    </div>
  );
}

export const ConceptNode = memo(ConceptNodeImpl);
