export type Bounds = { x: number; y: number; width: number; height: number };
export type Box = { width: number; height: number };
export type Margins = { top: number; right: number; bottom: number; left: number };
export type Detail = "overview" | "detail";

export const READABLE_ZOOM = 0.6;
export const detailFor = (zoom: number): Detail => (zoom < READABLE_ZOOM ? "overview" : "detail");

export const OPEN_ZOOM = 0.9;
export const MAX_ZOOM = 1.75;

export function clampViewport(v: { x: number; y: number; zoom: number }, box: Box, [[x0, y0], [x1, y1]]: [[number, number], [number, number]], minZoom: number): { x: number; y: number; zoom: number } {
  const zoom = Math.min(MAX_ZOOM, Math.max(minZoom, v.zoom));
  const axis = (pos: number, size: number, from: number, to: number) => {
    const middle = (size / 2 - pos) / v.zoom, half = size / 2 / zoom;
    const kept = 2 * half >= to - from ? (from + to) / 2 : Math.min(to - half, Math.max(from + half, middle));
    return size / 2 - kept * zoom;
  };
  return { zoom, x: axis(v.x, box.width, x0, x1), y: axis(v.y, box.height, y0, y1) };
}

export const marginsFor = (phone: boolean): Margins => (phone ? { top: 16, right: 46, bottom: 16, left: 12 } : { top: 16, right: 52, bottom: 76, left: 24 });

export function fitViewport(bounds: Bounds, box: Box, m: Margins): { x: number; y: number; zoom: number } {
  const w = Math.max(1, box.width - m.left - m.right), h = Math.max(1, box.height - m.top - m.bottom);
  const zoom = Math.min(1, w / bounds.width, h / bounds.height);
  return { zoom, x: m.left + (w - bounds.width * zoom) / 2 - bounds.x * zoom, y: m.top + (h - bounds.height * zoom) / 2 - bounds.y * zoom };
}

/** Keep panning inside the fitted graph; extraBottom leaves room for phone UI. */
export function panExtent(bounds: Bounds, fitZoom: number, m: Margins, extraBottom = 0): [[number, number], [number, number]] {
  return [
    [bounds.x - m.left / fitZoom, bounds.y - m.top / fitZoom],
    [bounds.x + bounds.width + m.right / fitZoom, bounds.y + bounds.height + m.bottom / fitZoom + extraBottom / 0.8],
  ];
}

export const lineScale = (zoom: number): number => Math.min(4, Math.max(1, 0.8 / zoom));

export const overviewTitleSize = (zoom: number, shortestLane: number): number => Math.min(15 / zoom, shortestLane * 0.7);
