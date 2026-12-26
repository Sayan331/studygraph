/**
 * 13-curated.spec.ts - a curated roadmap's three levels (stages, modules, concepts) as graph and path, on a laptop and a phone. API mocked.
 * Pictures go to CURATED_SHOTS (default test-output/curated/). The checks: opening by click, tap and keyboard, Back, one stage loaded at a time,
 * the zoom limits on the cards, ticks counted on every level, links into another stage, and nothing wider than a phone.
 */
import { expect, test, type Page } from "@playwright/test";
import { load, madeUp, openCurated, type Data } from "./curatedMocks";

const DIR = process.env.CURATED_SHOTS ?? "../test-output/curated";
const SIZES = { laptop: { width: 1366, height: 768 }, phone: { width: 390, height: 844 } };
const DATA = load();

/** The biggest stage and its biggest module: the hardest screen of each level. */
function hardest(data: Data) {
  const size = (s: Data["overview"]["stages"][number]) => s.modules.reduce((n, m) => n + m.concept_ids.length, 0);
  const stage = [...data.overview.stages].sort((a, b) => size(b) - size(a))[0]!;
  const biggest = [...stage.modules].sort((a, b) => b.concept_ids.length - a.concept_ids.length)[0]!;
  return { stage, biggest, stageNumber: data.overview.stages.indexOf(stage) + 1, moduleNumber: stage.modules.indexOf(biggest) + 1 };
}

const zoomOf = (page: Page) => page.locator(".react-flow__viewport").evaluate((e) => new DOMMatrix(getComputedStyle(e).transform).a);
const fit = (page: Page) => page.getByRole("button", { name: "Fit whole graph on screen" });
const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const noSideScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const shot = async (page: Page, name: string) => { await page.waitForTimeout(600); await page.screenshot({ path: `${DIR}/${name}.png` }); };

for (const [size, viewport] of Object.entries(SIZES)) {
  test(`pictures of every level, ${size}`, async ({ page }) => {
    test.setTimeout(120_000);
    const { stage, biggest } = hardest(DATA);
    await openCurated(page, DATA, viewport, "?view=graph");
    await page.locator(".react-flow__node-card").first().waitFor();
    await shot(page, `${size}-1-stages-graph`);
    await fit(page).click();
    await shot(page, `${size}-1-stages-graph-fit`);
    await page.getByRole("tab", { name: "Path" }).click();
    await shot(page, `${size}-1-stages-path`);
    await openCurated(page, DATA, viewport, `?view=graph&stage=${stage.id}`);
    await page.locator(".react-flow__node-card").first().waitFor();
    await shot(page, `${size}-2-modules-graph`);
    await page.getByRole("tab", { name: "Path" }).click();
    await shot(page, `${size}-2-modules-path`);
    await openCurated(page, DATA, viewport, `?view=graph&stage=${stage.id}&module=${biggest.id}`);
    await page.locator(".react-flow__node-concept").first().waitFor();
    await shot(page, `${size}-3-concepts-graph`);
    await page.locator(".react-flow__node-concept button").first().click();
    await expect(page.getByRole("complementary", { name: /^Details:/ })).toBeVisible();
    await shot(page, `${size}-3-concepts-graph-selected`);
    await openCurated(page, DATA, viewport, `?view=path&stage=${stage.id}&module=${biggest.id}`);
    await expect(page.getByRole("heading", { level: 3 }).first()).toBeVisible();
    await shot(page, `${size}-3-concepts-path`);
    expect(await noSideScroll(page)).toBe(true);
  });

  test(`click down the levels and Back up them, loading only the opened stage, ${size}`, async ({ page }) => {
    const { stage, biggest, stageNumber, moduleNumber } = hardest(DATA);
    const asked = await openCurated(page, DATA, viewport);
    expect(asked.filter((p) => p.includes("/stages/"))).toEqual([]);
    if (size === "laptop") await fit(page).click();
    await page.getByRole("button", { name: new RegExp(`^Open stage ${stageNumber}:`) }).click();
    await expect(heading(page)).toHaveText(stage.title);
    if (size === "laptop") await fit(page).click();
    await page.getByRole("button", { name: new RegExp(`^Open module ${moduleNumber}:`) }).click();
    await expect(heading(page)).toHaveText(biggest.title);
    expect([...new Set(asked.filter((p) => p.includes("/stages/")))]).toEqual([`/roadmaps/${DATA.overview.id}/stages/${stage.id}`]);
    if (size === "laptop") await expect(page.locator(".react-flow__node-concept")).toHaveCount(biggest.concept_ids.length);
    else await expect(page.getByRole("checkbox")).toHaveCount(biggest.concept_ids.length);
    await page.goBack();
    await expect(heading(page)).toHaveText(stage.title);
    await page.goBack();
    await expect(heading(page)).toHaveText(DATA.overview.title);
    await page.goForward();
    await expect(heading(page)).toHaveText(stage.title);
    await page.getByRole("button", { name: "All stages" }).click();
    await expect(heading(page)).toHaveText(DATA.overview.title);
    expect(await noSideScroll(page)).toBe(true);
  });

  test(`zoom and pan limits on the cards, ${size}`, async ({ page }) => {
    await openCurated(page, DATA, viewport, "?view=graph");
    const zoomIn = page.getByRole("button", { name: "Zoom in" }), zoomOut = page.getByRole("button", { name: "Zoom out" });
    await fit(page).click();
    await page.waitForTimeout(600);
    const fitted = await zoomOf(page);
    await expect(zoomOut).toHaveAttribute("aria-disabled", "true");
    await page.mouse.move(viewport.width / 2, viewport.height / 2);
    for (let i = 0; i < 15; i++) await page.mouse.wheel(0, 600);
    await page.waitForTimeout(400);
    expect(await zoomOf(page)).toBeCloseTo(fitted, 3);
    for (let i = 0; i < 15; i++) await page.mouse.wheel(0, -600);
    await page.waitForTimeout(400);
    expect(await zoomOf(page)).toBeCloseTo(1.75, 3);
    await expect(zoomIn).toHaveAttribute("aria-disabled", "true");
    const pane = (await page.locator(".react-flow__pane").boundingBox())!;
    for (let i = 0; i < 6; i++) { await page.mouse.move(pane.x + 20, pane.y + 20); await page.mouse.down(); await page.mouse.move(pane.x + pane.width - 20, pane.y + pane.height - 20, { steps: 4 }); await page.mouse.up(); }
    const visible = await page.locator(".react-flow__node-card").evaluateAll((els) => els.filter((e) => { const r = e.getBoundingClientRect(); return r.right > 0 && r.bottom > 0 && r.left < window.innerWidth && r.top < window.innerHeight; }).length);
    expect(visible).toBeGreaterThan(0);                                        // dragged as far as it goes, the cards are still there
  });
}

test("keyboard only: open a stage, a module and a concept", async ({ page }) => {
  const { stage, biggest, stageNumber, moduleNumber } = hardest(DATA);
  await openCurated(page, DATA, SIZES.laptop, "?view=graph");
  const tabTo = async (name: RegExp) => {
    const target = page.getByRole("button", { name });
    for (let i = 0; i < 80; i++) { await page.keyboard.press("Tab"); if (await target.evaluate((e) => e === document.activeElement)) return target; }
    throw new Error(`Tab never reached ${name}`);
  };
  const first = await tabTo(new RegExp(`^Open stage ${stageNumber}:`));
  await expect(first).toBeInViewport({ ratio: 0.9 });                          // focusing an off-screen card brings it into view
  await page.keyboard.press("Enter");
  await expect(heading(page)).toHaveText(stage.title);
  await expect(heading(page)).toBeFocused();
  await tabTo(new RegExp(`^Open module ${moduleNumber}:`));
  await page.keyboard.press("Enter");
  await expect(heading(page)).toHaveText(biggest.title);
  const slugs = DATA.stages[stage.id]!.roadmap.concepts.filter((c) => c.module_id === biggest.id);
  const concept = slugs.find((c) => c.slug === DATA.stages[stage.id]!.roadmap.study_order.find((s) => slugs.some((x) => x.slug === s)))!;
  await page.locator(".react-flow__node-concept button").first().waitFor();
  await tabTo(new RegExp(`^${concept.title.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")},`));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("complementary", { name: `Details: ${concept.title}` })).toBeVisible();
});

test("taps on a phone: stage, module, concept", async ({ browser }) => {
  const context = await browser.newContext({ hasTouch: true, isMobile: true, baseURL: "http://localhost:3000", colorScheme: "dark" });
  const page = await context.newPage();
  const { stage, biggest, stageNumber, moduleNumber } = hardest(DATA);
  await openCurated(page, DATA, SIZES.phone, "?view=graph");
  await fit(page).tap();
  await page.waitForTimeout(600);
  await page.getByRole("button", { name: new RegExp(`^Open stage ${stageNumber}:`) }).tap();
  await expect(heading(page)).toHaveText(stage.title);
  await fit(page).tap();
  await page.waitForTimeout(600);
  await page.getByRole("button", { name: new RegExp(`^Open module ${moduleNumber}:`) }).tap();
  await expect(heading(page)).toHaveText(biggest.title);
  await page.locator(".react-flow__node-concept button").first().waitFor();
  await fit(page).tap();
  await page.waitForTimeout(600);
  await page.locator(".react-flow__node-concept button").first().tap();
  await expect(page.getByRole("complementary", { name: /^Details:/ })).toBeVisible();
  await context.close();
});

test("a tick is counted on every level, and a prerequisite in another stage is a link to it", async ({ page }) => {
  const data = madeUp();
  const second = data.overview.stages[1]!;
  const total = data.overview.progress.total;
  await openCurated(page, data, SIZES.laptop, `?view=path&stage=${second.id}&module=${second.modules[0]!.id}`);
  const box = page.getByRole("checkbox").first();
  await page.getByRole("listitem").filter({ has: box }).locator("label").first().click();
  await expect(box).toBeChecked();
  await expect(page.getByTestId("progress-line")).toContainText(`1 of ${second.modules[0]!.concept_ids.length} done here · 1 of ${total} concepts done`);
  await page.getByRole("button", { name: second.title }).click();
  await expect(page.getByRole("button", { name: /^Open module 1:/ })).toHaveAccessibleName(/1 of \d+ done$/);
  await page.getByRole("button", { name: "All stages" }).click();
  await expect(page.getByRole("button", { name: /^Open stage 2:/ })).toHaveAccessibleName(/1 of \d+ done$/);
  await page.goBack();
  await page.getByRole("button", { name: /^Open module 1:/ }).click();
  await page.getByText("Needs first:").first().getByRole("button").first().click();      // the last concept of stage 1
  await expect(heading(page)).toHaveText(data.overview.stages[0]!.modules.at(-1)!.title);
  await expect(page).toHaveURL(/concept=c33/);
  await page.getByRole("tab", { name: "Graph" }).click();
  const panel = page.getByRole("complementary", { name: /^Details: Concept 33:/ });
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("button", { name: /Find a video/ })).toHaveCount(0);
  await panel.getByRole("button", { name: /^Concept 34:.*\(Stage 2/ }).click();
  await expect(page.getByRole("complementary", { name: /^Details: Concept 34:/ })).toBeVisible();
});
