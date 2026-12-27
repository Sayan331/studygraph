"use client";
/**
 * CardGraph.tsx - the stage level and the module level of a curated roadmap as a graph: one card each, arrows for "needed by".
 * Behaviour, the same as the concept graph:
 * - Opens readable at the first card, zooming stops where everything fits and at MAX_ZOOM, and it cannot be dragged out of view.
 * - A card is a real button: click, tap or Enter opens it. Pointing at or focusing it lights what it needs and what needs it, and fades the rest.
 * - Only neighbouring cards are joined all the time; a card's other links appear while it is pointed at or focused (see lib/curated.ts).
 */
import { Background, BackgroundVariant, BaseEdge, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow, type Edge, type EdgeProps, type Node, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { calm, useBoxSize, useKeepInside, ZoomButtons } from "../graph/zoom";
import { CARD, cardLayout, columnsFor, doneLine, nearby, routeBetween, type Card, type CardLink, type Point } from "@/lib/curated";
import { fitViewport, MAX_ZOOM, marginsFor, OPEN_ZOOM, panExtent } from "@/lib/graphZoom";
import { CHAIN, moduleColor } from "@/lib/theme";

type CardData = Card & { kind: string; color: number; lit: boolean; dimmed: boolean; onOpen: (id: string) => void; onPoint: (id: string | null) => void };
type CardFlowNode = Node<CardData, "card">;

function CardNodeImpl({ data: d, positionAbsoluteX, positionAbsoluteY }: NodeProps<CardFlowNode>) {
  const rf = useReactFlow();
  const percent = d.total ? (d.done / d.total) * 100 : 0;
  return (
    <div style={{ width: CARD.width, height: CARD.height, opacity: d.dimmed ? 0.4 : 1 }} className="transition-opacity"
      // on movement, not on entering: a level that opens under a still mouse must not light whatever landed there
      onPointerMove={(e) => { if (e.pointerType === "mouse") d.onPoint(d.id); }} onPointerLeave={() => d.onPoint(null)}>
      <Handle type="source" position={Position.Right} className="!size-1 !border-0 !bg-transparent" isConnectable={false} />
      <Handle type="target" position={Position.Left} className="!size-1 !border-0 !bg-transparent" isConnectable={false} />
      <button type="button" onClick={() => d.onOpen(d.id)} aria-label={[`Open ${d.kind} ${d.number}: ${d.title}`, d.detail, doneLine(d)].filter(Boolean).join(", ")}
        onFocus={(e) => {
          if (!e.currentTarget.matches(":focus-visible")) return;
          d.onPoint(d.id);
          const at = e.currentTarget.getBoundingClientRect(), view = e.currentTarget.closest(".react-flow")?.getBoundingClientRect();
          if (view && at.left >= view.left && at.right <= view.right && at.top >= view.top && at.bottom <= view.bottom) return;
          void rf.setCenter(positionAbsoluteX + CARD.width / 2, positionAbsoluteY + CARD.height / 2, { zoom: rf.getZoom(), duration: calm(200) });
        }}
        onBlur={() => d.onPoint(null)}
        className="flex size-full flex-col rounded-2xl border-[0.8px] bg-panel p-3 text-left hover:bg-panel2"
        style={{ borderColor: d.lit ? CHAIN.stroke : "var(--line-strong)", boxShadow: d.lit ? `0 0 14px ${CHAIN.glow}` : undefined }}>
        <span className="flex items-start gap-2">
          <span aria-hidden className="grid size-6 shrink-0 place-items-center rounded-full border-2 text-[11px] font-bold" style={{ borderColor: moduleColor(d.color, 70) }}>{d.number}</span>
          <span className="line-clamp-2 text-[14px] font-semibold leading-5" title={d.title}>{d.title}</span>
        </span>
        <span className="mt-auto text-[12px] text-muted">{d.detail}</span>
        {d.total > 0 && <>
          <span className="text-[12px] text-muted">{doneLine(d)}</span>
          <span aria-hidden className="mt-1 block h-1 overflow-hidden rounded-full bg-white/10"><span className="block h-full rounded-full" style={{ width: `${percent}%`, background: moduleColor(d.color, 62) }} /></span>
        </>}
      </button>
    </div>
  );
}

/** A line along the corners worked out for it, instead of React Flow's own curve. */
function RoutedEdge({ id, data, style, markerEnd }: EdgeProps<Edge<{ points: Point[] }, "routed">>) {
  return <BaseEdge id={id} path={data!.points.map((p, i) => `${i ? "L" : "M"}${p.x},${p.y}`).join(" ")} style={style} markerEnd={markerEnd} />;
}

const nodeTypes = { card: memo(CardNodeImpl) };
const edgeTypes = { routed: RoutedEdge };

type Props = { cards: Card[]; links: CardLink[]; kind: "stage" | "module"; hue: (index: number) => number; phone: boolean; onOpen: (id: string) => void };

function Inner({ cards, links, kind, hue, phone, onOpen }: Props) {
  const rf = useReactFlow();
  const [boxRef, box] = useBoxSize();
  const [pointed, setPointed] = useState<string | null>(null);
  const columns = columnsFor(cards.length, phone);
  const layout = useMemo(() => cardLayout(cards.length, columns), [cards.length, columns]);
  const near = useMemo(() => (pointed ? new Set([pointed, ...links.flatMap((l) => (l.source === pointed ? [l.target] : l.target === pointed ? [l.source] : []))]) : null), [pointed, links]);

  const nodes = useMemo<Node[]>(() => cards.map((c, i): CardFlowNode => ({
    id: c.id, type: "card", position: { x: layout.positions[i]!.x, y: layout.positions[i]!.y }, width: CARD.width, height: CARD.height,
    draggable: false, selectable: false, focusable: false, zIndex: 3, style: { pointerEvents: "all" },
    data: { ...c, kind, color: hue(c.number - 1), lit: pointed !== null && (near?.has(c.id) ?? false), dimmed: near !== null && !near.has(c.id), onOpen, onPoint: setPointed },
  })), [cards, layout, kind, hue, pointed, near, onOpen]);

  const edges = useMemo<Edge[]>(() => {
    const at = new Map(cards.map((c, i) => [c.id, layout.positions[i]!]));
    return links.flatMap((l) => {
      const from = at.get(l.source), to = at.get(l.target);
      if (!from || !to) return [];
      const lit = pointed !== null && (l.source === pointed || l.target === pointed);
      if (!lit && !nearby(from, to)) return [];
      return [{
        id: `${l.source}->${l.target}`, source: l.source, target: l.target, type: "routed", data: { points: routeBetween(from, to, columns) }, selectable: false, focusable: false, zIndex: lit ? 2 : 0,
        markerEnd: { type: MarkerType.ArrowClosed, color: lit ? CHAIN.marker : "#8a84a8", width: 16, height: 16 },
        style: lit ? { stroke: CHAIN.stroke, strokeWidth: 2.5 } : { stroke: "#8a84a8", strokeWidth: 1.2, opacity: pointed ? 0.06 : 0.35 },
      }];
    });
  }, [cards, links, layout, columns, pointed]);

  const bounds = useMemo(() => ({ x: 0, y: 0, width: layout.width, height: layout.height }), [layout]);
  const margins = marginsFor(phone);
  const fit = box.w > 0 && box.h > 0 ? fitViewport(bounds, { width: box.w, height: box.h }, margins) : null;
  const limits = fit ? { translateExtent: panExtent(bounds, fit.zoom, margins) } : {};

  const opened = useRef(false);
  useEffect(() => {
    if (opened.current || !fit) return;
    opened.current = true;
    // everything visible when that is readable, otherwise readable at the first card, centred across when the columns fit
    void rf.setViewport(fit.zoom >= OPEN_ZOOM ? fit : { x: Math.max(margins.left, (box.w - layout.width * OPEN_ZOOM) / 2), y: margins.top, zoom: OPEN_ZOOM });
  }, [rf, fit, margins, box.w, layout.width]);
  useKeepInside({ active: true, width: box.w, height: box.h, extent: limits.translateExtent, minZoom: fit?.zoom, opened });

  return (
    <div ref={boxRef} className="graph-canvas size-full">
      <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} minZoom={fit?.zoom ?? 0.05} maxZoom={MAX_ZOOM} {...limits} proOptions={{ hideAttribution: true }}
        nodesDraggable={false} nodesConnectable={false} nodesFocusable={false} edgesFocusable={false} elementsSelectable={false}
        aria-label={`Graph of ${kind}s: an arrow points to a ${kind} that needs the one it starts from. Use Tab to move between them and Enter to open one.`}>
        <Background variant={BackgroundVariant.Dots} gap={22} size={1} color="transparent" />
        <ZoomButtons minZoom={fit?.zoom ?? 0.05} onFit={() => { if (fit) void rf.setViewport(fit, { duration: calm(300) }); }} />
      </ReactFlow>
    </div>
  );
}

export function CardGraph(props: Props) {
  return <ReactFlowProvider><Inner {...props} /></ReactFlowProvider>;
}
