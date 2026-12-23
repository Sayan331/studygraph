/** graphZoom.test.ts - the zoom rules (fit, pan limit, what is drawn when) and the text contrast on the graph's canvas. */
import { describe, expect, it } from "vitest";
import roadmapJson from "../../lib/sample/roadmap.json";
import { layoutGraph } from "@/lib/graphModel";
import { clampViewport, detailFor, fitViewport, MAX_ZOOM, OPEN_ZOOM, lineScale, marginsFor, overviewTitleSize, panExtent, READABLE_ZOOM } from "@/lib/graphZoom";
import { roadmapView } from "@/lib/schemas";
import { MODULE_HUES } from "@/lib/theme";

const layout = layoutGraph(roadmapView.parse(roadmapJson));
const bounds = { x: 6, y: 16, width: layout.width - 12, height: layout.height - 30 };

describe("fitViewport", () => {
  for (const [name, box, phone] of [["desktop", { width: 1440, height: 760 }, false], ["phone", { width: 390, height: 600 }, true], ["wide and short", { width: 1900, height: 300 }, false]] as const) {
    it(`shows the whole graph inside the margins (${name})`, () => {
      const m = marginsFor(phone), v = fitViewport(bounds, box, m);
      expect(bounds.x * v.zoom + v.x).toBeGreaterThanOrEqual(m.left - 0.01);
      expect((bounds.x + bounds.width) * v.zoom + v.x).toBeLessThanOrEqual(box.width - m.right + 0.01);
      expect(bounds.y * v.zoom + v.y).toBeGreaterThanOrEqual(m.top - 0.01);
      expect((bounds.y + bounds.height) * v.zoom + v.y).toBeLessThanOrEqual(box.height - m.bottom + 0.01);
    });
  }
  it("does not enlarge a small graph", () => expect(fitViewport({ x: 0, y: 0, width: 100, height: 100 }, { width: 1000, height: 800 }, marginsFor(false)).zoom).toBe(1));
});

describe("panExtent", () => {
  it("is exactly the screen in the tight direction when fitted, so a fitted graph cannot be dragged away", () => {
    const box = { width: 1440, height: 760 }, m = marginsFor(false), v = fitViewport(bounds, box, m);
    const [[x0, y0], [x1, y1]] = panExtent(bounds, v.zoom, m);
    expect(Math.max((x1 - x0) * v.zoom - box.width, (y1 - y0) * v.zoom - box.height)).toBeCloseTo(0, 3);
  });
  it("leaves room below for a phone's bottom sheet", () => {
    expect(panExtent(bounds, 0.2, marginsFor(true), 240)[1][1] - panExtent(bounds, 0.2, marginsFor(true))[1][1]).toBeCloseTo(300);
  });
});

describe("clampViewport (after a resize)", () => {
  const m = marginsFor(false), box = { width: 1440, height: 760 }, fit = fitViewport(bounds, box, m), extent = panExtent(bounds, fit.zoom, m);
  it("leaves a view inside the limits alone", () => {
    const inside = { zoom: 1, x: -200, y: -100 }, got = clampViewport(inside, box, extent, fit.zoom);
    expect(got.x).toBeCloseTo(inside.x);
    expect(got.y).toBeCloseTo(inside.y);
    expect(got.zoom).toBe(1);
  });
  it("raises a zoom that is now too far out, and lowers one too far in", () => {
    expect(clampViewport({ x: 0, y: 0, zoom: fit.zoom / 3 }, box, extent, fit.zoom).zoom).toBe(fit.zoom);
    expect(clampViewport({ x: 0, y: 0, zoom: 4 }, box, extent, fit.zoom).zoom).toBe(MAX_ZOOM);
  });
  it("brings a graph that is off the screen back into view", () => {
    const got = clampViewport({ x: -99999, y: 99999, zoom: 1 }, box, extent, fit.zoom);
    expect((bounds.x + bounds.width) * got.zoom + got.x).toBeGreaterThan(box.width - m.right * 4);
    expect(bounds.y * got.zoom + got.y).toBeGreaterThanOrEqual(0);
    expect(bounds.y * got.zoom + got.y).toBeLessThan(box.height);
  });
  it("opens readable", () => expect(detailFor(OPEN_ZOOM)).toBe("detail"));
});

describe("what is drawn at a zoom", () => {
  it("switches to the overview below the readable zoom", () => {
    expect(detailFor(READABLE_ZOOM)).toBe("detail");
    expect(detailFor(READABLE_ZOOM - 0.01)).toBe("overview");
  });
  it("thickens lines as the graph shrinks, within limits", () => {
    expect(lineScale(1.6)).toBe(1);
    expect(lineScale(0.4)).toBe(2);
    expect(lineScale(0.05)).toBe(4);
  });
  it("keeps module titles about 15px on screen but inside their lane", () => {
    expect(overviewTitleSize(0.3, 136) * 0.3).toBeCloseTo(15);
    expect(overviewTitleSize(0.1, 136)).toBeCloseTo(95.2);
  });
});

/** WCAG contrast of text on the canvas and on the half-transparent module bands over it (colours as in globals.css and LaneNode). */
describe("text contrast on the graph canvas", () => {
  type Rgb = [number, number, number];
  const hex = (h: string): Rgb => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)) as Rgb;
  const hsl = (h: number, s: number, l: number): Rgb => [0, 8, 4].map((n) => { const k = (n + h / 30) % 12, a = (s / 100) * Math.min(l, 100 - l) / 100; return 255 * (l / 100 - a * Math.max(-1, Math.min(k - 3, 9 - k, 1))); }) as Rgb;
  const mix = (top: Rgb, under: Rgb, alpha: number): Rgb => top.map((v, i) => v * alpha + under[i]! * (1 - alpha)) as Rgb;
  const lum = (c: Rgb) => c.map((v) => { const s = v / 255; return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; }).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i]!, 0);
  const contrast = (a: Rgb, b: Rgb) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi! + 0.05) / (lo! + 0.05); };

  it("is at least 4.5:1 for concept labels, module titles and the grey concept count, on every module colour", () => {
    const canvas = hex("#1b1631");
    for (const h of MODULE_HUES) {
      // color-mix(hue 9%, rgba(44,36,74,.5)): the mix's colour and alpha are both weighted
      const alpha = 0.09 + 0.91 * 0.5;
      const band = mix(mix(hsl(h, 39, 60), hex("#2c244a"), 0.09 / alpha), canvas, alpha);
      for (const back of [canvas, band]) {
        for (const text of [hex("#ececf1"), hsl(h, 39, 78), hsl(h, 39, 82), hex("#c3c3c3")]) expect(contrast(text, back)).toBeGreaterThanOrEqual(4.5);
      }
    }
  });
});
