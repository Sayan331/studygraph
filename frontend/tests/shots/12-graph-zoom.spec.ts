/**
 * 12-graph-zoom.spec.ts - pictures of the graph at fit, middle and close zoom (26, 35 and 100 concepts, desktop and phone). API mocked.
 * GRAPH_SHOTS=before|after chooses the folder under test-output/graph-zoom/. Also checks the zoom and pan limits, the overview and the highlight.
 */
import { expect, test, type Page } from "@playwright/test";
import { mockRoadmap, openGraph, sample } from "./graphMocks";

const DIR = `../test-output/graph-zoom/${process.env.GRAPH_SHOTS ?? "after"}`;
const SIZES = { desktop: { width: 1440, height: 900 }, phone: { width: 390, height: 844 } };
const ROADMAPS = { "26": sample, "35": mockRoadmap(35, 7), "100": mockRoadmap(100, 15) };

async function shoot(page: Page, name: string) { await page.waitForTimeout(700); await page.screenshot({ path: `${DIR}/${name}.png` }); }

for (const [size, viewport] of Object.entries(SIZES)) for (const [n, roadmap] of Object.entries(ROADMAPS)) {
  test(`pictures: ${n} concepts, ${size}`, async ({ page }) => {
    await openGraph(page, roadmap, viewport);
    await page.getByRole("button", { name: "Fit whole graph on screen" }).click();
    await shoot(page, `${n}-${size}-1-fit`);
    const zoomIn = page.getByRole("button", { name: "Zoom in" });
    for (let i = 0; i < 3; i++) { await zoomIn.click(); await page.waitForTimeout(250); }
    await shoot(page, `${n}-${size}-2-middle`);
    for (let i = 0; i < 3; i++) { if (await zoomIn.isEnabled()) await zoomIn.click(); await page.waitForTimeout(250); }
    await shoot(page, `${n}-${size}-3-close`);
  });
}

const zoomOf = (page: Page) => page.locator(".react-flow__viewport").evaluate((e) => new DOMMatrix(getComputedStyle(e).transform).a);
const lanesBox = (page: Page) => page.evaluate(() => {
  const r = [...document.querySelectorAll(".react-flow__node-lane")].map((e) => e.getBoundingClientRect());
  const view = document.querySelector(".react-flow")!.getBoundingClientRect();
  return { left: Math.min(...r.map((x) => x.left)) - view.left, right: view.right - Math.max(...r.map((x) => x.right)), top: Math.min(...r.map((x) => x.top)) - view.top, bottom: view.bottom - Math.max(...r.map((x) => x.bottom)), width: view.width, height: view.height };
});
const opacity = (page: Page, selector: string) => page.locator(selector).first().evaluate((e) => getComputedStyle(e).opacity);
const fitButton = (page: Page) => page.getByRole("button", { name: "Fit whole graph on screen" });

async function drag(page: Page, dx: number, dy: number) {
  const box = (await page.locator(".react-flow__pane").boundingBox())!;
  const x = box.x + box.width / 2, y = box.y + box.height / 2;
  for (let i = 0; i < 4; i++) { await page.mouse.move(x, y); await page.mouse.down(); await page.mouse.move(x + dx, y + dy, { steps: 5 }); await page.mouse.up(); }
}

for (const [size, viewport] of Object.entries(SIZES)) for (const [n, roadmap] of Object.entries(ROADMAPS)) {
  test(`zoom limit and pan limit: ${n} concepts, ${size}`, async ({ page }) => {
    await openGraph(page, roadmap, viewport);
    await fitButton(page).click();
    await page.waitForTimeout(600);
    const fitted = await zoomOf(page), box = await lanesBox(page);
    for (const side of [box.left, box.right, box.top, box.bottom]) expect(side).toBeGreaterThanOrEqual(8);     // whole roadmap on screen, with a margin
    expect(Math.min(box.left + box.right, box.top + box.bottom)).toBeLessThan(110);                            // and it fills the screen in one direction

    for (let i = 0; i < 3; i++) if (await page.getByRole("button", { name: "Zoom out" }).isEnabled()) await page.getByRole("button", { name: "Zoom out" }).click();
    await page.waitForTimeout(500);
    expect(await zoomOf(page)).toBeCloseTo(fitted, 3);                                                         // cannot zoom out further

    for (const [dx, dy] of [[900, 900], [-900, -900]] as const) {
      await drag(page, dx, dy);
      const b = await lanesBox(page);
      expect(Math.min(b.width - b.left - b.right, b.width)).toBeGreaterThan(0);
      for (const side of [b.left, b.right, b.top, b.bottom]) expect(side).toBeGreaterThanOrEqual(0);           // a fitted graph cannot be dragged away
    }
    for (let i = 0; i < 6; i++) { if (await page.getByRole("button", { name: "Zoom in" }).isEnabled()) await page.getByRole("button", { name: "Zoom in" }).click(); await page.waitForTimeout(220); }
    for (const [dx, dy] of [[900, 900], [-900, -900]] as const) {
      await drag(page, dx, dy);
      const b = await lanesBox(page);
      expect(b.left, "graph dragged off to the right").toBeLessThan(b.width - 40);
      expect(b.right, "graph dragged off to the left").toBeLessThan(b.width - 40);
      expect(b.top, "graph dragged off the bottom").toBeLessThan(b.height - 40);
      expect(b.bottom, "graph dragged off the top").toBeLessThan(b.height - 40);
    }
  });
}

test("zoomed out: labels give way to module titles with counts, Prepare is hidden, nothing moves", async ({ page }) => {
  await openGraph(page, ROADMAPS["100"], SIZES.desktop);
  const positions = () => page.locator(".react-flow__node").evaluateAll((els) => els.map((e) => (e as HTMLElement).style.transform).join("|"));
  await fitButton(page).click();
  await page.waitForTimeout(600);
  await expect(page.locator(".graph-canvas")).toHaveAttribute("data-detail", "overview");
  expect(await opacity(page, ".concept-label")).toBe("0");
  await expect(page.locator(".lane-overview").first()).toBeVisible();
  await expect(page.locator(".lane-overview").first()).toContainText("· 7 concepts");
  expect((await page.locator(".lane-overview").first().boundingBox())!.height).toBeGreaterThanOrEqual(12);       // readable on screen
  await expect(page.getByRole("button", { name: /^Prepare this module:/ })).toHaveCount(0);                     // hidden: not clickable, not in Tab order
  const overview = await positions();
  for (let i = 0; i < 7; i++) { if (await zoomOf(page) >= 0.6) break; await page.getByRole("button", { name: "Zoom in" }).click(); await page.waitForTimeout(250); }
  await expect(page.locator(".graph-canvas")).toHaveAttribute("data-detail", "detail");
  await expect.poll(() => opacity(page, ".concept-label")).toBe("1");
  await expect(page.getByRole("button", { name: /^Prepare this module:/ }).first()).toBeVisible();
  expect(await positions()).toBe(overview);
});

test("pointing at, focusing and tapping a concept light its links and fade the rest", async ({ page }) => {
  await openGraph(page, ROADMAPS["26"], SIZES.desktop);
  await fitButton(page).click();
  await page.waitForTimeout(600);
  const faded = () => page.locator(".react-flow__node-concept .concept").evaluateAll((els) => els.filter((e) => (e as HTMLElement).style.opacity === "0.4").length);
  const node = page.getByRole("button", { name: /^Transformer Architecture Fundamentals/ });
  await node.hover();
  await expect.poll(faded).toBe(26 - 15);
  await page.mouse.move(2, 2);
  await expect.poll(faded).toBe(0);
  const before = await page.locator(".react-flow__viewport").getAttribute("style");
  await node.focus();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Tab");                                                    // a real keyboard focus
  await expect(node).toBeFocused();
  await expect.poll(faded).toBe(26 - 15);
  expect(await page.locator(".react-flow__viewport").getAttribute("style")).toBe(before);   // already on screen: the fitted view stays put
  await node.blur();
  await expect.poll(faded).toBe(0);
  await node.click();
  await expect(page.getByRole("complementary", { name: /Details: Transformer Architecture Fundamentals/ })).toBeVisible();
  await page.mouse.move(2, 2);
  await expect.poll(faded).toBe(26 - 15);                                              // a tap keeps it lit (it selects)
});

test("a finger tap on a phone opens the concept and lights its links", async ({ browser }) => {
  const context = await browser.newContext({ hasTouch: true, isMobile: true, baseURL: "http://localhost:3000", colorScheme: "dark" });
  const page = await context.newPage();
  await openGraph(page, ROADMAPS["26"], SIZES.phone);
  await fitButton(page).tap();
  await page.waitForTimeout(600);
  await page.getByRole("button", { name: /^Transformer Architecture Fundamentals/ }).tap();
  await expect(page.getByRole("complementary", { name: /Details: Transformer Architecture Fundamentals/ })).toBeVisible();
  await expect.poll(() => page.locator(".react-flow__node-concept .concept").evaluateAll((els) => els.filter((e) => (e as HTMLElement).style.opacity === "0.4").length)).toBe(26 - 15);
  await context.close();
});

test("reduced motion: the fit button jumps instead of gliding", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await openGraph(page, ROADMAPS["26"], SIZES.desktop);
  await page.getByRole("button", { name: "Zoom in" }).click();
  await fitButton(page).click();
  await page.waitForTimeout(40);
  const early = await zoomOf(page);
  await page.waitForTimeout(500);
  expect(await zoomOf(page)).toBe(early);
});
