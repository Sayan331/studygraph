/**
 * 13-curated.spec.ts - a curated roadmap's three levels (stages, modules, concepts) as graph and path, on a laptop and a phone. API mocked.
 * Pictures go to CURATED_SHOTS (default test-output/curated/). The checks: opening by click, tap and keyboard, Back, one stage loaded at a time,
 * the zoom limits on the cards, ticks counted on every level, links into another stage, and nothing wider than a phone.
 */
import { expect, test, type Page } from "@playwright/test";
import { load, madeUp, openCurated, type Data } from "./curatedMocks";
import { cardLayout, columnsFor, moduleCards, moduleLinks, moduleNeeds, nearby } from "../../lib/curated";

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

/** A stage's module grid: its links, and which of them join cards that are not neighbours. */
function grid(data: Data, stageId: string, phone: boolean) {
  const stage = data.overview.stages.find((s) => s.id === stageId)!;
  const cards = moduleCards(data.overview, stage);
  const at = cardLayout(cards.length, columnsFor(cards.length, phone)).positions;
  const links = moduleLinks(data.overview, stage);
  const spot = (id: string) => at[cards.findIndex((c) => c.id === id)]!;
  return { stage, cards, links, beside: links.filter((l) => nearby(spot(l.source), spot(l.target))) };
}

/** The number of the module card with the most links that are only drawn when it is pointed at. */
function farCard(data: Data, stageId: string, phone: boolean): number {
  const { cards, links, beside } = grid(data, stageId, phone);
  const hidden = (id: string) => links.filter((l) => !beside.includes(l) && (l.source === id || l.target === id)).length;
  return [...cards].sort((a, b) => hidden(b.id) - hidden(a.id))[0]!.number;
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
    // the card with the most links to cards that are not beside it, focused by keyboard so that they are drawn
    const far = farCard(DATA, stage.id, size === "phone");
    for (let i = 0; i < 60 && !(await page.evaluate((n) => document.activeElement?.getAttribute("aria-label")?.startsWith(`Open module ${n}:`) ?? false, far)); i++) await page.keyboard.press("Tab");
    await shot(page, `${size}-2-modules-graph-focused`);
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

for (const [size, viewport] of Object.entries(SIZES)) {
  test(`only neighbouring cards are joined until a card is pointed at or focused, ${size}`, async ({ page }) => {
    const { stage } = hardest(DATA);
    const { cards, links, beside } = grid(DATA, stage.id, size === "phone");
    await openCurated(page, DATA, viewport, `?view=graph&stage=${stage.id}`);
    await page.locator(".react-flow__node-card").first().waitFor();
    const drawn = page.locator(".react-flow__edge");
    await expect(drawn).toHaveCount(beside.length);
    const number = farCard(DATA, stage.id, size === "phone"), id = cards[number - 1]!.id;
    const touching = links.filter((l) => l.source === id || l.target === id);
    const wanted = new Set([...beside, ...touching]).size;
    expect(wanted).toBeGreaterThan(beside.length);                              // otherwise this shows nothing
    const card = page.getByRole("button", { name: new RegExp(`^Open module ${number}:`) });
    for (let i = 0; i < 60 && !(await card.evaluate((e) => e === document.activeElement)); i++) await page.keyboard.press("Tab");
    await expect(drawn).toHaveCount(wanted);
    await card.evaluate((e: HTMLElement) => e.blur());
    await expect(drawn).toHaveCount(beside.length);
    if (size === "laptop") {
      await fit(page).click();
      await page.waitForTimeout(600);
      await card.hover();
      await expect(drawn).toHaveCount(wanted);
    }
  });

  test(`the path view: needs of a module, numbers within the module, the title once, ${size}`, async ({ page }) => {
    const { stage } = hardest(DATA);
    const needs = moduleNeeds(DATA.overview, DATA.overview.stages.find((s) => s.id === stage.id)!);
    const inMain = page.getByText(DATA.overview.title);
    await openCurated(page, DATA, viewport, "?view=path");
    await expect(inMain).toHaveCount(1);
    await openCurated(page, DATA, viewport, `?view=path&stage=${stage.id}`);
    await expect(inMain).toHaveCount(1);
    await expect(page.getByText("Needs first:")).toHaveCount([...needs.values()].filter((n) => n.length).length);
    const [moduleId, first] = [...needs.entries()].find(([, n]) => n.length)!;
    await page.getByRole("listitem").filter({ has: page.getByText("Needs first:") }).first().getByRole("button").nth(1).click();
    await expect(heading(page)).toHaveText(DATA.overview.stages.flatMap((s) => s.modules).find((m) => m.id === first[0]!.moduleId)!.title);
    const shown = DATA.overview.stages.flatMap((s) => s.modules).find((m) => m.id === first[0]!.moduleId)!;
    await expect(page.getByRole("checkbox")).toHaveCount(shown.concept_ids.length);
    await expect(page.getByText(`1 of ${shown.concept_ids.length} · `)).toHaveCount(1);
    await expect(inMain).toHaveCount(1);
    expect(moduleId).toBeTruthy();
  });
}

test("a concept that slides under a still mouse is not lit; moving onto it lights it", async ({ page }) => {
  const data = madeUp();
  const stage = data.overview.stages[0]!, first = stage.modules[0]!;
  data.stages[stage.id]!.roadmap.edges = [];                                   // no links: pointing at one concept dims all the others
  await openCurated(page, data, SIZES.laptop, `?view=graph&stage=${stage.id}&module=${first.id}`);
  const nodes = page.locator(".react-flow__node-concept button");
  await nodes.first().waitFor();
  const dimmed = () => page.locator(".react-flow__node-concept").evaluateAll((els) => els.filter((e) => {
    let o = 1;
    for (let x: Element | null = e.querySelector("button"); x && x !== e.parentElement; x = x.parentElement) o *= Number(getComputedStyle(x).opacity);
    return o < 0.9;
  }).length);
  const press = async (name: string) => { await page.getByRole("button", { name }).focus(); await page.keyboard.press("Enter"); await page.waitForTimeout(700); };
  await press("Fit whole graph on screen");
  const box = (await nodes.first().boundingBox())!;
  const at = { x: box.x + box.width / 2, y: box.y + 12 };
  await page.mouse.move(at.x, at.y);
  await expect.poll(dimmed).toBe(first.concept_ids.length - 1);               // the mouse moved onto it: lit
  await page.mouse.move(5, 700);
  await press("Zoom in");
  await press("Zoom in");
  await page.mouse.move(at.x, at.y);                                           // whatever is there now is pointed at, which is right
  await page.mouse.move(5, 700);
  await page.mouse.move(at.x, at.y);
  const under = () => page.evaluate((p) => document.elementFromPoint(p.x, p.y)?.closest(".react-flow__node-concept")?.getAttribute("data-id") ?? null, at);
  expect(await under()).toBeNull();                                            // zoomed, the spot is empty
  await press("Fit whole graph on screen");                                    // the graph moves back under the still mouse
  expect(await under()).not.toBeNull();
  expect(await dimmed()).toBe(0);
});
