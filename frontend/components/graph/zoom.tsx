"use client";
import { ControlButton, Controls, useReactFlow, useViewport } from "@xyflow/react";
import { Maximize2, Minus, Plus } from "lucide-react";
import { useEffect, useRef, useState, type RefObject } from "react";
import { clampViewport, MAX_ZOOM } from "@/lib/graphZoom";

export const calm = (ms: number) => (window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : ms);

export function ZoomButtons({ minZoom, onFit }: { minZoom: number; onFit: () => void }) {
  const rf = useReactFlow();
  const { zoom } = useViewport();
  const atMax = zoom >= MAX_ZOOM - 0.001, atMin = zoom <= minZoom + 0.001;
  return (
    <Controls showInteractive={false} showZoom={false} showFitView={false} position="top-right" aria-label="Graph zoom controls">
      <ControlButton onClick={() => { if (!atMax) void rf.zoomIn({ duration: calm(200) }); }} aria-disabled={atMax} aria-label="Zoom in" title="Zoom in"><Plus size={16} aria-hidden /></ControlButton>
      <ControlButton onClick={() => { if (!atMin) void rf.zoomOut({ duration: calm(200) }); }} aria-disabled={atMin} aria-label="Zoom out" title="Zoom out"><Minus size={16} aria-hidden /></ControlButton>
      <ControlButton onClick={onFit} aria-label="Fit whole graph on screen" title="Fit whole graph"><Maximize2 size={15} aria-hidden /></ControlButton>
    </Controls>
  );
}

export function useBoxSize() {
  const ref = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => { if (e) setBox({ w: Math.round(e.contentRect.width), h: Math.round(e.contentRect.height) }); });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, box] as const;
}

type Keep = { active: boolean; width: number; height: number; extent: [[number, number], [number, number]] | undefined; minZoom: number | undefined; opened: RefObject<boolean> };

export function useKeepInside({ active, width, height, extent, minZoom, opened }: Keep): void {
  const rf = useReactFlow();
  const limits = useRef({ extent, minZoom });
  useEffect(() => { limits.current = { extent, minZoom }; });
  useEffect(() => {
    if (!active || width === 0 || height === 0) return;
    const timer = setTimeout(() => {
      const { extent: area, minZoom: least } = limits.current;
      if (!area || least === undefined || !opened.current) return;
      const now = rf.getViewport(), next = clampViewport(now, { width, height }, area, least);
      if (Math.abs(next.x - now.x) + Math.abs(next.y - now.y) > 0.5 || Math.abs(next.zoom - now.zoom) > 0.001) void rf.setViewport(next);
    }, 450);
    return () => clearTimeout(timer);
  }, [rf, active, width, height, opened]);
}
