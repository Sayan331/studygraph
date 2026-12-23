/**
 * graphZoom.ts - the pure rules for zooming the knowledge graph: the fit view (which is also the furthest zoom out), how far one can pan,
 * and what is drawn at a given zoom. No React, unit-tested.
 * Why one file: the planned larger planner replaces the lanes of a big roadmap with module cards; the cards can reuse these rules.
 */
export type Bounds = { x: number; y: number; width: number; height: number };
export type Box = { width: number; height: number };
export type Margins = { top: number; right: number; bottom: number; left: number };
export type Detail = "overview" | "detail";

/** Below this zoom the 13px concept labels are drawn under about 8px: too small to read (and a 26px button too small to click). */
export const READABLE_ZOOM = 0.6;
export const detailFor = (zoom: number): Detail => (zoom < READABLE_ZOOM ? "overview" : "detail");

/** The graph opens at this zoom (13px labels drawn at about 12px), and cannot be zoomed in further than MAX_ZOOM (circles about 75px). */
export const OPEN_ZOOM = 0.9;
export const MAX_ZOOM = 1.75;

/**
 * The nearest view that respects the limits: zoom between `minZoom` and MAX_ZOOM (keeping the middle of the screen where it is), then pushed
 * back inside `extent`; where the screen is larger than the extent, centred on it. Used after a resize, which changes the limits.
 */
export function clampViewport(v: { x: number; y: number; zoom: number }, box: Box, [[x0, y0], [x1, y1]]: [[number, number], [number, number]], minZoom: number): { x: number; y: number; zoom: number } {
  const zoom = Math.min(MAX_ZOOM, Math.max(minZoom, v.zoom));
  const axis = (pos: number, size: number, from: number, to: number) => {
    const middle = (size / 2 - pos) / v.zoom, half = size / 2 / zoom;          // in graph coordinates
    const kept = 2 * half >= to - from ? (from + to) / 2 : Math.min(to - half, Math.max(from + half, middle));
    return size / 2 - kept * zoom;
  };
  return { zoom, x: axis(v.x, box.width, x0, x1), y: axis(v.y, box.height, y0, y1) };
}

/** Space kept free around the fitted graph, in screen pixels: room for the zoom buttons (right) and, on a desktop, the legend (bottom). */
export const marginsFor = (phone: boolean): Margins => (phone ? { top: 16, right: 46, bottom: 16, left: 12 } : { top: 16, right: 52, bottom: 76, left: 24 });

/** The view that shows the whole graph inside the margins, centred. Never enlarges a small graph beyond its real size. */
export function fitViewport(bounds: Bounds, box: Box, m: Margins): { x: number; y: number; zoom: number } {
  const w = Math.max(1, box.width - m.left - m.right), h = Math.max(1, box.height - m.top - m.bottom);
  const zoom = Math.min(1, w / bounds.width, h / bounds.height);
  return { zoom, x: m.left + (w - bounds.width * zoom) / 2 - bounds.x * zoom, y: m.top + (h - bounds.height * zoom) / 2 - bounds.y * zoom };
}

/**
 * The area (in graph coordinates) that the screen may move over: the graph plus the margins as they look when fitted. So a fitted graph cannot
 * be dragged at all, and a zoomed-in one cannot be dragged out of view. `extraBottom` (screen pixels at zoom 0.8) lets a phone's bottom sheet
 * cover the screen and the last row still be moved above it.
 */
export function panExtent(bounds: Bounds, fitZoom: number, m: Margins, extraBottom = 0): [[number, number], [number, number]] {
  return [
    [bounds.x - m.left / fitZoom, bounds.y - m.top / fitZoom],
    [bounds.x + bounds.width + m.right / fitZoom, bounds.y + bounds.height + m.bottom / fitZoom + extraBottom / 0.8],
  ];
}

/** Lines are thickened as the graph shrinks, so they do not fade into the background (1 = as designed, up to 4 times). */
export const lineScale = (zoom: number): number => Math.min(4, Math.max(1, 0.8 / zoom));

/** Module title size in graph units for the overview: about 15px on screen, but never so tall that titles of neighbouring modules touch. */
export const overviewTitleSize = (zoom: number, shortestLane: number): number => Math.min(15 / zoom, shortestLane * 0.7);
