"use client";
/**
 * GraphView.tsx - the knowledge graph (React Flow): module lanes, concept circles, curved prerequisite edges, minimap, zoom/fit buttons.
 * Behaviour (the chosen layout, 20 Dec 2026):
 * - Desktop opens zoomed on the first module; phone centres on the selected node.
 * - Selecting a concept lights its whole prerequisite chain (everything it needs and unlocks) and dims the rest to 40%.
 * - Cross-module edges are faint unless they belong to the selected chain.
 * - Zooming out stops where the whole roadmap fits, and the roadmap cannot be dragged out of view.
 * - Zoomed far out ("overview"), concept labels give way to large module titles with counts; the switch is CSS only, so nothing moves.
 * - Pointing at or focusing a concept lights its chain, the same as selecting it.
 * Layout and status come from lib/graphModel.ts (pure, unit-tested); this file only turns them into React Flow nodes and edges.
 */
import { Background, BackgroundVariant, ControlButton, Controls, MarkerType, MiniMap, ReactFlow, ReactFlowProvider, useReactFlow, useViewport, type Edge, type Node } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Maximize2, Minus, Plus } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { moduleStates } from "@/lib/modules";
import { drawnEdges, chainOf, conceptStatus, layoutGraph, radiusFor, saysOrder } from "@/lib/graphModel";
import { detailFor, fitViewport, lineScale, marginsFor, overviewTitleSize, panExtent } from "@/lib/graphZoom";
import { doneIdSet } from "@/lib/progress";
import type { PathStep, RoadmapView } from "@/lib/schemas";
import { CHAIN, moduleColor } from "@/lib/theme";
import { ConceptNode, type ConceptFlowNode } from "./ConceptNode";
import { LaneNode, LaneTitleNode } from "./LaneNode";
import { Legend } from "./Legend";

const nodeTypes = { concept: ConceptNode, lane: LaneNode, laneTitle: LaneTitleNode };

/** Read-only display (the landing page): no panning, zooming, minimap, controls or legend; `highlight` is lit as if selected and the view fits its chain. */
export type ReadOnlyView = { highlight: string; fitSlugs?: string[]; padding?: number; maxZoom?: number; shrink?: number };   // shrink < 1 zooms out a little after fitting, to leave a margin for labels
type Props = { roadmap: RoadmapView; steps: PathStep[]; selected: string | null; onSelect: (slug: string | null) => void; onPrepareModule: (moduleId: string) => void; phone: boolean; readOnly?: ReadOnlyView };

/** Writes what the current zoom means onto the graph's box as CSS values, so zooming redraws no node and no edge. */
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
  // How far the lanes' left edge has slid off the screen: the large titles follow it, so they stay readable when panned or zoomed.
  useEffect(() => { mark.current?.closest<HTMLElement>(".graph-canvas")?.style.setProperty("--pan-left", `${Math.max(0, -x / zoom - 8)}px`); }, [x, zoom]);
  return <span ref={mark} hidden />;
}

const calm = (ms: number) => (window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : ms);

function Inner({ roadmap, steps, selected: selectedProp, onSelect, onPrepareModule, phone, readOnly }: Props) {
  const rf = useReactFlow();
  const selected = readOnly ? readOnly.highlight : selectedProp;
  const boxRef = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const el = boxRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => { if (e) setBox({ w: Math.round(e.contentRect.width), h: Math.round(e.contentRect.height) }); });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const boxWidth = box.w, boxHeight = box.h;
  const layout = useMemo(() => layoutGraph(roadmap), [roadmap]);
  const stepBySlug = useMemo(() => new Map(steps.map((s) => [s.concept_slug, s])), [steps]);
  const [pointed, setPointed] = useState<string | null>(null);        // under the mouse, or holding keyboard focus
  const lit = readOnly ? selected : pointed ?? selected;
  const chain = useMemo(() => (lit ? chainOf(roadmap, lit) : null), [roadmap, lit]);
  const concepts = useMemo(() => new Map(roadmap.concepts.map((c) => [c.slug, c])), [roadmap]);
  const doneIds = useMemo(() => doneIdSet(roadmap.progress), [roadmap.progress]);
  const moduleOf = useMemo(() => new Map(layout.nodes.map((n) => [n.slug, n.moduleIndex])), [layout]);

  const waitingModules = useMemo(() => new Set(readOnly ? [] : moduleStates(roadmap, steps).filter((m) => !m.prepared).map((m) => m.moduleId)), [roadmap, steps, readOnly]);

  const nodes = useMemo<Node[]>(() => {
    const lanes: Node[] = layout.lanes.flatMap((l) => [
      { id: `lane-${l.moduleId}`, type: "lane", position: { x: l.x, y: l.y }, data: { title: l.title, moduleIndex: l.index, width: l.width, height: l.height }, draggable: false, selectable: false, focusable: false, zIndex: -2, width: l.width, height: l.height },
      { id: `lane-title-${l.moduleId}`, type: "laneTitle", position: { x: l.x + 16, y: l.y + 8 }, data: { title: l.title, moduleId: l.moduleId, moduleIndex: l.index, waiting: waitingModules.has(l.moduleId), count: roadmap.concepts.filter((c) => c.module_id === l.moduleId).length, width: l.width, onPrepare: onPrepareModule }, initialWidth: l.width - 32, initialHeight: 28, draggable: false, selectable: false, focusable: false, zIndex: 4 },
    ]);
    const order = new Map(roadmap.study_order.map((s, i) => [s, i]));
    const concept = [...layout.nodes].sort((a, b) => (order.get(a.slug) ?? 0) - (order.get(b.slug) ?? 0)).map((n): ConceptFlowNode => {
      const c = concepts.get(n.slug)!;
      return {
        id: n.slug, type: "concept", position: { x: n.x - n.radius, y: n.y - n.radius }, draggable: false, selectable: false, focusable: false, zIndex: 3,      // fixed: a changing order moves the element and drops keyboard focus
        width: radiusFor(c.level) * 2, height: radiusFor(c.level) * 2,        // stated, so a redrawn node is never hidden for a frame (that drops focus)
        style: readOnly ? undefined : { pointerEvents: "all" },        // React Flow turns the mouse off on nodes that cannot be dragged or selected
        data: { slug: n.slug, title: c.title, level: c.level, time: stepBySlug.get(n.slug)?.time_label ?? "", radius: radiusFor(c.level), moduleIndex: n.moduleIndex, status: conceptStatus(stepBySlug.get(n.slug)),
          selected: selected === n.slug, dimmed: chain !== null && !chain.has(n.slug), inChain: chain?.has(n.slug) ?? false, done: doneIds.has(c.id), readOnly: !!readOnly, onSelect, onPoint: setPointed },
      };
    });
    return [...lanes, ...concept];
  }, [layout, roadmap.study_order, roadmap.concepts, concepts, doneIds, stepBySlug, chain, selected, onSelect, waitingModules, onPrepareModule, readOnly]);

  const columnOf = useMemo(() => new Map(layout.nodes.map((n) => [n.slug, n.column])), [layout]);
  const edges = useMemo<Edge[]>(() => drawnEdges(roadmap).map((e) => {
    const both = chain !== null && chain.has(e.source) && chain.has(e.target);
    const ordered = saysOrder(e);
    const inChain = both && ordered;                                   // an alternative is never lit as something to learn first
    const cross = moduleOf.get(e.source) !== moduleOf.get(e.target);
    const dimmed = chain !== null && !both;
    // an alternative has no direction, so draw it left to right whichever way it was written
    const flip = !ordered && (columnOf.get(e.source) ?? 0) > (columnOf.get(e.target) ?? 0);
    return {
      id: `${e.source}->${e.target}`, source: flip ? e.target : e.source, target: flip ? e.source : e.target, type: "default", selectable: false, focusable: false, zIndex: inChain ? 2 : 0,
      markerEnd: inChain ? { type: MarkerType.ArrowClosed, color: CHAIN.marker, width: 14, height: 14 } : undefined,
      style: inChain ? { stroke: CHAIN.stroke, strokeWidth: "calc(3px * var(--line-scale, 1))", filter: `drop-shadow(0 0 5px ${CHAIN.glow})` }
        : { stroke: moduleColor(moduleOf.get(e.source) ?? 0, 70, 50), strokeWidth: "calc(1.4px * var(--line-scale, 1))", opacity: dimmed ? 0.05 : `calc(${cross ? 0.12 : 0.34} + var(--line-boost, 0))`, strokeDasharray: ordered ? undefined : "6 5" },
    };
  }), [roadmap, chain, moduleOf, columnOf]);

  // The whole roadmap: the box that holds every lane. The view that fits it is as far out as one can zoom.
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

  // Opening view: desktop = zoomed on the first module; phone = centred on the selected node (or the first concept).
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current || boxWidth === 0) return;               // wait until the box has a size, or the zoom limit is not known yet
    if (readOnly) return;                                     // read-only views are fitted by React Flow itself (fitView props below)
    opened.current = true;
    const first = layout.lanes[0];
    const target = layout.nodes.find((n) => n.slug === (selected ?? roadmap.study_order[0]));
    if (phone && target) void rf.setCenter(target.x, target.y, { zoom: 0.8 });
    else if (first) void rf.fitView({ nodes: [{ id: `lane-${first.moduleId}` }], padding: 0.04, maxZoom: 1.1 });
  }, [rf, layout, phone, selected, roadmap.study_order, readOnly, boxWidth]);

  // Read-only pictures (landing page): fit the lit concepts once the nodes have sizes, and again whenever the frame changes size.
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
    const timers = [setTimeout(fit, 120), setTimeout(fit, 500), setTimeout(fit, 1200)];     // React Flow may still be settling node sizes; fitting again is harmless
    return () => timers.forEach(clearTimeout);
  }, [rf, readOnly, boxWidth, boxHeight, fitSlugs, fitPadding, fitMax]);

  // Selecting a concept brings it to the middle (the phone sheet covers the bottom, so aim a little higher).
  useEffect(() => {
    if (!selected || readOnly) return;
    const n = layout.nodes.find((x) => x.slug === selected);
    if (n) {
      const zoom = Math.max(rf.getZoom(), phone ? 0.8 : 0.75);
      // On a phone the bottom sheet covers the lower ~30% of the screen: aim so the node sits in the middle of what is still visible.
      const sheetShift = phone ? (window.innerHeight * 0.15) / zoom : 0;
      void rf.setCenter(n.x, n.y + sheetShift, { zoom, duration: calm(350) });
    }
  }, [selected, layout, rf, phone, readOnly]);

  return (
    <div ref={boxRef} className={readOnly ? "size-full" : "graph-canvas size-full"}>
    <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} minZoom={readOnly ? 0.15 : fit?.zoom ?? 0.05} maxZoom={1.6} {...limits} proOptions={{ hideAttribution: true }}
      nodesDraggable={false} nodesConnectable={false} nodesFocusable={false} edgesFocusable={false} elementsSelectable={false} onPaneClick={() => onSelect(null)}
      {...(readOnly ? { panOnDrag: false, zoomOnScroll: false, zoomOnPinch: false, zoomOnDoubleClick: false, panOnScroll: false, preventScrolling: false, role: "img" } : {})}
      aria-label={readOnly ? "Picture of a knowledge graph: concepts connected by prerequisites, with one chain highlighted." : "Knowledge graph of concepts. Use Tab to move between concepts and Enter to open one."}>
      {readOnly ? <Background variant={BackgroundVariant.Dots} gap={28} size={1} color="#2e2a3a" /> : <ZoomStyle shortestLane={shortestLane} />}
      {!phone && !readOnly && <MiniMap className="graph-minimap" pannable zoomable ariaLabel="Minimap" nodeColor={(n) => (n.type === "concept" ? moduleColor((n.data as { moduleIndex: number }).moduleIndex, 60) : "transparent")} bgColor="#1c1730" maskColor="rgba(18,17,22,0.55)" maskStrokeColor="rgba(255,255,255,0.35)" maskStrokeWidth={1.5} style={{ background: "#1c1730", border: "0.8px solid rgba(255,255,255,.12)", borderRadius: 16, overflow: "hidden" }} />}
      {!readOnly && <Controls showInteractive={false} showZoom={false} showFitView={false} position="top-right" aria-label="Graph zoom controls">
        <ControlButton onClick={() => void rf.zoomIn({ duration: calm(200) })} aria-label="Zoom in" title="Zoom in"><Plus size={16} aria-hidden /></ControlButton>
        <ControlButton onClick={() => void rf.zoomOut({ duration: calm(200) })} aria-label="Zoom out" title="Zoom out"><Minus size={16} aria-hidden /></ControlButton>
        <ControlButton onClick={fitAll} aria-label="Fit whole graph on screen" title="Fit whole graph"><Maximize2 size={15} aria-hidden /></ControlButton>
      </Controls>}
      {!phone && !readOnly && <Legend />}
    </ReactFlow>
    </div>
  );
}

export function GraphView(props: Props) {
  return <ReactFlowProvider><Inner {...props} /></ReactFlowProvider>;
}
