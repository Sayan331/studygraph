"use client";
import { Background, BackgroundVariant, MarkerType, MiniMap, ReactFlow, ReactFlowProvider, useReactFlow, useViewport, type Edge, type Node } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useEffect, useMemo, useRef, useState } from "react";
import { moduleStates } from "@/lib/modules";
import { COLUMN_W, drawnEdges, chainOf, conceptStatus, layoutGraph, radiusFor, saysOrder } from "@/lib/graphModel";
import { MAX_ZOOM, OPEN_ZOOM, detailFor, fitViewport, lineScale, marginsFor, overviewTitleSize, panExtent } from "@/lib/graphZoom";
import { doneIdSet } from "@/lib/progress";
import type { PathStep, RoadmapView } from "@/lib/schemas";
import { CHAIN, moduleColor } from "@/lib/theme";
import { ConceptNode, type ConceptFlowNode } from "./ConceptNode";
import { LaneNode, LaneTitleNode } from "./LaneNode";
import { Legend } from "./Legend";
import { calm, useBoxSize, useKeepInside, ZoomButtons } from "./zoom";

const nodeTypes = { concept: ConceptNode, lane: LaneNode, laneTitle: LaneTitleNode };

export type ReadOnlyView = { highlight: string; fitSlugs?: string[]; padding?: number; maxZoom?: number; shrink?: number };
type Props = { roadmap: RoadmapView; steps: PathStep[]; selected: string | null; onSelect: (slug: string | null) => void; onPrepareModule: (moduleId: string) => void; phone: boolean; readOnly?: ReadOnlyView; curated?: { hue: number }; fromChat?: boolean };

function ZoomStyle({ shortestLane }: { shortestLane: number }) {
  const { x, zoom } = useViewport();
  const mark = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const el = mark.current?.closest<HTMLElement>(".graph-canvas");
    if (!el) return;
    el.dataset.detail = detailFor(zoom);
    el.style.setProperty("--zoom", String(zoom));
    el.style.setProperty("--line-scale", String(lineScale(zoom)));
    el.style.setProperty("--title-size", `${overviewTitleSize(zoom, shortestLane)}px`);
  }, [zoom, shortestLane]);
  useEffect(() => { mark.current?.closest<HTMLElement>(".graph-canvas")?.style.setProperty("--pan-left", `${Math.max(0, -x / zoom - 8)}px`); }, [x, zoom]);
  return <span ref={mark} hidden />;
}

function Inner({ roadmap, steps, selected: selectedProp, onSelect, onPrepareModule, phone, readOnly, curated, fromChat = false }: Props) {
  const rf = useReactFlow();
  const selected = readOnly ? readOnly.highlight : selectedProp;
  const [boxRef, box] = useBoxSize();
  const boxWidth = box.w, boxHeight = box.h;
  const layout = useMemo(() => layoutGraph(roadmap), [roadmap]);
  const hue = curated?.hue ?? 0, isCurated = curated !== undefined;
  const stepBySlug = useMemo(() => new Map(steps.map((s) => [s.concept_slug, s])), [steps]);
  const [pointed, setPointed] = useState<string | null>(null);
  const lit = readOnly ? selected : pointed ?? selected;
  const chain = useMemo(() => (lit ? chainOf(roadmap, lit) : null), [roadmap, lit]);
  const concepts = useMemo(() => new Map(roadmap.concepts.map((c) => [c.slug, c])), [roadmap]);
  const doneIds = useMemo(() => doneIdSet(roadmap.progress), [roadmap.progress]);
  const moduleOf = useMemo(() => new Map(layout.nodes.map((n) => [n.slug, n.moduleIndex])), [layout]);

  const waitingModules = useMemo(() => new Set(readOnly || fromChat ? [] : moduleStates(roadmap, steps).filter((m) => !m.prepared).map((m) => m.moduleId)), [roadmap, steps, readOnly, fromChat]);

  const nodes = useMemo<Node[]>(() => {
    const lanes: Node[] = layout.lanes.flatMap((l) => [
      { id: `lane-${l.moduleId}`, type: "lane", position: { x: l.x, y: l.y }, data: { title: l.title, moduleIndex: l.index + hue, width: l.width, height: l.height }, draggable: false, selectable: false, focusable: false, zIndex: -2, width: l.width, height: l.height },
      { id: `lane-title-${l.moduleId}`, type: "laneTitle", position: { x: l.x + 16, y: l.y + 8 }, data: { title: l.title, moduleId: l.moduleId, moduleIndex: l.index + hue, waiting: waitingModules.has(l.moduleId), count: roadmap.concepts.filter((c) => c.module_id === l.moduleId).length, width: l.width, onPrepare: onPrepareModule }, initialWidth: l.width - 32, initialHeight: 28, draggable: false, selectable: false, focusable: false, zIndex: 4 },
    ]);
    const order = new Map(roadmap.study_order.map((s, i) => [s, i]));
    const concept = [...layout.nodes].sort((a, b) => (order.get(a.slug) ?? 0) - (order.get(b.slug) ?? 0)).map((n): ConceptFlowNode => {
      const c = concepts.get(n.slug)!;
      return {
        // Keep node order stable so React does not move a focused element.
        id: n.slug, type: "concept", position: { x: n.x - n.radius, y: n.y - n.radius }, draggable: false, selectable: false, focusable: false, zIndex: 3,
        // Explicit sizes prevent a frame of hidden nodes and lost focus.
        width: radiusFor(c.level) * 2, height: radiusFor(c.level) * 2,
        // React Flow disables pointer events on nodes that cannot be dragged or selected.
        style: readOnly ? undefined : { pointerEvents: "all" },
        data: { slug: n.slug, title: c.title, level: c.level, time: stepBySlug.get(n.slug)?.time_label ?? "", radius: radiusFor(c.level), moduleIndex: n.moduleIndex + hue, curated: isCurated, status: conceptStatus(stepBySlug.get(n.slug)),
          selected: selected === n.slug, dimmed: chain !== null && !chain.has(n.slug), inChain: chain?.has(n.slug) ?? false, done: doneIds.has(c.id), readOnly: !!readOnly, onSelect, onPoint: setPointed },
      };
    });
    return [...lanes, ...concept];
  }, [layout, roadmap.study_order, roadmap.concepts, concepts, doneIds, stepBySlug, chain, selected, onSelect, waitingModules, onPrepareModule, readOnly, hue, isCurated]);

  const columnOf = useMemo(() => new Map(layout.nodes.map((n) => [n.slug, n.column])), [layout]);
  const edges = useMemo<Edge[]>(() => drawnEdges(roadmap).map((e) => {
    const both = chain !== null && chain.has(e.source) && chain.has(e.target);
    const ordered = saysOrder(e);
    const inChain = both && ordered;
    const cross = moduleOf.get(e.source) !== moduleOf.get(e.target);
    const dimmed = chain !== null && !both;
    const flip = !ordered && (columnOf.get(e.source) ?? 0) > (columnOf.get(e.target) ?? 0);
    return {
      id: `${e.source}->${e.target}`, source: flip ? e.target : e.source, target: flip ? e.source : e.target, type: "default", selectable: false, focusable: false, zIndex: inChain ? 2 : 0,
      markerEnd: inChain ? { type: MarkerType.ArrowClosed, color: CHAIN.marker, width: 14, height: 14 } : undefined,
      style: inChain ? { stroke: CHAIN.stroke, strokeWidth: "calc(3px * var(--line-scale, 1))", filter: `drop-shadow(0 0 5px ${CHAIN.glow})` }
        : { stroke: moduleColor((moduleOf.get(e.source) ?? 0) + hue, 70, 50), strokeWidth: "calc(1.4px * var(--line-scale, 1))", opacity: dimmed ? 0.05 : `calc(${cross ? 0.12 : 0.34} + var(--line-boost, 0))`, strokeDasharray: ordered ? undefined : "6 5" },
    };
  }), [roadmap, chain, moduleOf, columnOf, hue]);

  const bounds = useMemo(() => {
    const top = layout.lanes[0]?.y ?? 0, last = layout.lanes.at(-1);
    return { x: 6, y: top, width: layout.width - 12, height: (last ? last.y + last.height : layout.height) - top };
  }, [layout]);
  const margins = marginsFor(phone);
  const fit = boxWidth > 0 && boxHeight > 0 ? fitViewport(bounds, { width: boxWidth, height: boxHeight }, margins) : null;
  const sheet = phone && lit !== null && selected !== null ? boxHeight * 0.4 : 0;
  const limits = readOnly || !fit ? {} : { translateExtent: panExtent(bounds, fit.zoom, margins, sheet) };
  const shortestLane = Math.min(...layout.lanes.map((l) => l.height), 1000);
  const fitAll = () => { if (fit) void rf.setViewport(fit, { duration: calm(300) }); };

  const opened = useRef(false);
  useEffect(() => {
    if (opened.current || !fit) return;
    if (readOnly) return;
    opened.current = true;
    const zoom = Math.max(OPEN_ZOOM, fit.zoom);
    const target = selected ? layout.nodes.find((n) => n.slug === selected) : undefined;
    const first = layout.lanes[0];
    if (target) void rf.setCenter(target.x, target.y + (phone ? (window.innerHeight * 0.15) / zoom : 0), { zoom });
    else if (first) {
      const column = Math.min(...layout.nodes.filter((n) => n.moduleIndex === 0).map((n) => n.x), Infinity) - COLUMN_W / 2;
      const left = column > first.x + COLUMN_W ? column : first.x;
      void rf.setViewport({ x: margins.left - left * zoom, y: margins.top - first.y * zoom, zoom });
    }
  }, [rf, layout, phone, selected, readOnly, fit, margins]);

  useKeepInside({ active: !readOnly, width: boxWidth, height: boxHeight, extent: limits.translateExtent, minZoom: fit?.zoom, opened });

  const fitSlugs = readOnly ? (readOnly.fitSlugs ?? [...(chain ?? [])]).join("|") : "";
  const fitPadding = readOnly?.padding ?? 0.12, fitMax = readOnly?.maxZoom ?? 1.2;
  useEffect(() => {
    if (!readOnly || boxWidth === 0 || boxHeight === 0) return;
    const shrink = readOnly.shrink ?? 1;
    const fit = () => void rf.fitView({ nodes: fitSlugs.split("|").map((id) => ({ id })), padding: fitPadding, maxZoom: fitMax, duration: 0 }).then(() => {
      if (shrink === 1) return;
      const v = rf.getViewport();
      void rf.setViewport({ x: boxWidth / 2 - (boxWidth / 2 - v.x) * shrink, y: boxHeight / 2 - (boxHeight / 2 - v.y) * shrink, zoom: v.zoom * shrink });
    });
    fit();
    // Fit again while React Flow settles node sizes.
    const timers = [setTimeout(fit, 120), setTimeout(fit, 500), setTimeout(fit, 1200)];
    return () => timers.forEach(clearTimeout);
  }, [rf, readOnly, boxWidth, boxHeight, fitSlugs, fitPadding, fitMax]);

  useEffect(() => {
    if (!selected || readOnly) return;
    const n = layout.nodes.find((x) => x.slug === selected);
    if (n) {
      const zoom = Math.max(rf.getZoom(), phone ? 0.8 : 0.75);
      const sheetShift = phone ? (window.innerHeight * 0.15) / zoom : 0;
      void rf.setCenter(n.x, n.y + sheetShift, { zoom, duration: calm(350) });
    }
  }, [selected, layout, rf, phone, readOnly]);

  return (
    <div ref={boxRef} className={readOnly ? "size-full" : "graph-canvas size-full"}>
    <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} minZoom={readOnly ? 0.15 : fit?.zoom ?? 0.05} maxZoom={readOnly ? 1.6 : MAX_ZOOM} {...limits} proOptions={{ hideAttribution: true }}
      nodesDraggable={false} nodesConnectable={false} nodesFocusable={false} edgesFocusable={false} elementsSelectable={false} onPaneClick={() => onSelect(null)}
      {...(readOnly ? { panOnDrag: false, zoomOnScroll: false, zoomOnPinch: false, zoomOnDoubleClick: false, panOnScroll: false, preventScrolling: false, role: "img" } : {})}
      aria-label={readOnly ? "Picture of a knowledge graph: concepts connected by prerequisites, with one chain highlighted." : "Knowledge graph of concepts. Use Tab to move between concepts and Enter to open one."}>
      {readOnly ? <Background variant={BackgroundVariant.Dots} gap={28} size={1} color="#2e2a3a" /> : <ZoomStyle shortestLane={shortestLane} />}
      {!phone && !readOnly && <MiniMap className="graph-minimap" pannable zoomable ariaLabel="Minimap" nodeColor={(n) => (n.type === "concept" ? moduleColor((n.data as { moduleIndex: number }).moduleIndex, 60) : "transparent")} bgColor="#1c1730" maskColor="rgba(18,17,22,0.55)" maskStrokeColor="rgba(255,255,255,0.35)" maskStrokeWidth={1.5} style={{ background: "#1c1730", border: "0.8px solid rgba(255,255,255,.12)", borderRadius: 16, overflow: "hidden" }} />}
      {!readOnly && <ZoomButtons minZoom={fit?.zoom ?? 0.05} onFit={fitAll} />}
      {!phone && !readOnly && <Legend curated={isCurated} hue={hue} />}
    </ReactFlow>
    </div>
  );
}

export function GraphView(props: Props) {
  return <ReactFlowProvider><Inner {...props} /></ReactFlowProvider>;
}
