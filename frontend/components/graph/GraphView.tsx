"use client";
/**
 * GraphView.tsx - the knowledge graph (React Flow): module lanes, concept circles, curved prerequisite edges, minimap, zoom/fit buttons.
 * Behaviour (approved mock-C, 20 Dec 2026):
 * - Desktop opens zoomed on the first module; phone centres on the selected node.
 * - Selecting a concept lights its whole prerequisite chain (everything it needs and unlocks) and dims the rest to 40%.
 * - Cross-module edges are faint unless they belong to the selected chain.
 * Layout and status come from lib/graphModel.ts (pure, unit-tested); this file only turns them into React Flow nodes and edges.
 */
import { Background, BackgroundVariant, ControlButton, Controls, MarkerType, MiniMap, ReactFlow, ReactFlowProvider, useReactFlow, type Edge, type Node } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Maximize2, Minus, Plus } from "lucide-react";
import { useEffect, useMemo, useRef } from "react";
import { moduleStates } from "@/lib/modules";
import { chainOf, conceptStatus, layoutGraph, radiusFor } from "@/lib/graphModel";
import type { PathStep, RoadmapView } from "@/lib/schemas";
import { moduleColor } from "@/lib/theme";
import { ConceptNode, type ConceptFlowNode } from "./ConceptNode";
import { LaneNode, LaneTitleNode } from "./LaneNode";
import { Legend } from "./Legend";

const nodeTypes = { concept: ConceptNode, lane: LaneNode, laneTitle: LaneTitleNode };

type Props = { roadmap: RoadmapView; steps: PathStep[]; selected: string | null; onSelect: (slug: string | null) => void; onPrepareModule: (moduleId: string) => void; phone: boolean };

function Inner({ roadmap, steps, selected, onSelect, onPrepareModule, phone }: Props) {
  const rf = useReactFlow();
  const layout = useMemo(() => layoutGraph(roadmap), [roadmap]);
  const stepBySlug = useMemo(() => new Map(steps.map((s) => [s.concept_slug, s])), [steps]);
  const chain = useMemo(() => (selected ? chainOf(roadmap, selected) : null), [roadmap, selected]);
  const concepts = useMemo(() => new Map(roadmap.concepts.map((c) => [c.slug, c])), [roadmap]);
  const moduleOf = useMemo(() => new Map(layout.nodes.map((n) => [n.slug, n.moduleIndex])), [layout]);

  const waitingModules = useMemo(() => new Set(moduleStates(roadmap, steps).filter((m) => !m.prepared).map((m) => m.moduleId)), [roadmap, steps]);

  const nodes = useMemo<Node[]>(() => {
    const lanes: Node[] = layout.lanes.flatMap((l) => [
      { id: `lane-${l.moduleId}`, type: "lane", position: { x: l.x, y: l.y }, data: { title: l.title, moduleIndex: l.index, width: l.width, height: l.height }, draggable: false, selectable: false, focusable: false, zIndex: -2, style: { width: l.width, height: l.height } },
      { id: `lane-title-${l.moduleId}`, type: "laneTitle", position: { x: l.x + 16, y: l.y + 8 }, data: { title: l.title, moduleId: l.moduleId, moduleIndex: l.index, waiting: waitingModules.has(l.moduleId), onPrepare: onPrepareModule }, draggable: false, selectable: false, focusable: false, zIndex: 4 },
    ]);
    const order = new Map(roadmap.study_order.map((s, i) => [s, i]));
    const concept = [...layout.nodes].sort((a, b) => (order.get(a.slug) ?? 0) - (order.get(b.slug) ?? 0)).map((n): ConceptFlowNode => {
      const c = concepts.get(n.slug)!;
      return {
        id: n.slug, type: "concept", position: { x: n.x - n.radius, y: n.y - n.radius }, draggable: false, selectable: false, focusable: false, zIndex: chain?.has(n.slug) ? 3 : 1,
        data: { slug: n.slug, title: c.title, level: c.level, minutes: c.est_minutes, radius: radiusFor(c.est_minutes), moduleIndex: n.moduleIndex, status: conceptStatus(stepBySlug.get(n.slug)),
          selected: selected === n.slug, dimmed: chain !== null && !chain.has(n.slug), inChain: chain?.has(n.slug) ?? false, onSelect },
      };
    });
    return [...lanes, ...concept];
  }, [layout, roadmap.study_order, concepts, stepBySlug, chain, selected, onSelect, waitingModules, onPrepareModule]);

  const edges = useMemo<Edge[]>(() => roadmap.edges.map((e) => {
    const inChain = chain !== null && chain.has(e.source) && chain.has(e.target);
    const cross = moduleOf.get(e.source) !== moduleOf.get(e.target);
    const dimmed = chain !== null && !inChain;
    return {
      id: `${e.source}->${e.target}`, source: e.source, target: e.target, type: "default", selectable: false, focusable: false, zIndex: inChain ? 2 : 0,
      markerEnd: inChain ? { type: MarkerType.ArrowClosed, color: "#9cc2ff", width: 14, height: 14 } : undefined,
      style: inChain ? { stroke: "#9cc2ff", strokeWidth: 3, filter: "drop-shadow(0 0 5px #6aa6ff)" }
        : { stroke: moduleColor(moduleOf.get(e.source) ?? 0, 70, 50), strokeWidth: 1.4, opacity: dimmed ? 0.05 : cross ? 0.12 : 0.34 },
    };
  }), [roadmap.edges, chain, moduleOf]);

  // Opening view: desktop = zoomed on the first module; phone = centred on the selected node (or the first concept).
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current) return;
    opened.current = true;
    const first = layout.lanes[0];
    const target = layout.nodes.find((n) => n.slug === (selected ?? roadmap.study_order[0]));
    if (phone && target) void rf.setCenter(target.x, target.y, { zoom: 0.8 });
    else if (first) void rf.fitView({ nodes: [{ id: `lane-${first.moduleId}` }], padding: 0.04, maxZoom: 1.1 });
  }, [rf, layout, phone, selected, roadmap.study_order]);

  // Selecting a concept brings it to the middle (the phone sheet covers the bottom, so aim a little higher).
  useEffect(() => {
    if (!selected) return;
    const n = layout.nodes.find((x) => x.slug === selected);
    if (n) {
      const zoom = Math.max(rf.getZoom(), phone ? 0.8 : 0.75);
      // On a phone the bottom sheet covers the lower ~30% of the screen: aim so the node sits in the middle of what is still visible.
      const sheetShift = phone ? (window.innerHeight * 0.15) / zoom : 0;
      void rf.setCenter(n.x, n.y + sheetShift, { zoom, duration: 350 });
    }
  }, [selected, layout, rf, phone]);

  return (
    <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} minZoom={0.15} maxZoom={1.6} proOptions={{ hideAttribution: true }}
      nodesDraggable={false} nodesConnectable={false} nodesFocusable={false} edgesFocusable={false} elementsSelectable={false} onPaneClick={() => onSelect(null)}
      aria-label="Knowledge graph of concepts. Use Tab to move between concepts and Enter to open one.">
      <Background variant={BackgroundVariant.Dots} gap={28} size={1} color="#26325f" />
      {!phone && <MiniMap pannable zoomable ariaLabel="Minimap" nodeColor={(n) => (n.type === "concept" ? moduleColor((n.data as { moduleIndex: number }).moduleIndex, 60) : "transparent")} maskColor="rgba(10,15,31,0.7)" style={{ background: "#0d1430", border: "1px solid #1d2748" }} />}
      <Controls showInteractive={false} showZoom={false} showFitView={false} position="top-right" aria-label="Graph zoom controls">
        <ControlButton onClick={() => void rf.zoomIn({ duration: 200 })} aria-label="Zoom in" title="Zoom in"><Plus size={16} aria-hidden /></ControlButton>
        <ControlButton onClick={() => void rf.zoomOut({ duration: 200 })} aria-label="Zoom out" title="Zoom out"><Minus size={16} aria-hidden /></ControlButton>
        <ControlButton onClick={() => void rf.fitView({ padding: 0.04, duration: 300 })} aria-label="Fit whole graph on screen" title="Fit whole graph"><Maximize2 size={15} aria-hidden /></ControlButton>
      </Controls>
      {!phone && <Legend />}
    </ReactFlow>
  );
}

export function GraphView(props: Props) {
  return <ReactFlowProvider><Inner {...props} /></ReactFlowProvider>;
}
