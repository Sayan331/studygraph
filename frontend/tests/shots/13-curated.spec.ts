/**
 * 13-curated.spec.ts - a curated roadmap's three levels (stages, modules, concepts) as graph and path, on a laptop and a phone. API mocked.
 * Pictures go to CURATED_SHOTS (default test-output/curated/). The checks: opening by click, tap and keyboard, Back, one stage loaded at a time,
 * the zoom limits on the cards, ticks counted on every level, links into another stage, and nothing wider than a phone. Also the texts above the
 * roadmap and a stage, a concept's texts with answers folded, "Needs first" inside the module's card, and the "Interview first" switch.
 */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { load, madeUp, openCurated, type Data } from "./curatedMocks";
import { cardLayout, columnsFor, conceptCount, interviewIds, moduleCards, moduleLinks, moduleNeeds, nearby, stageCards } from "../../lib/curated";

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

/** `middle` is drawn below `above` and before `below`. */
async function expectBetween(above: Locator, middle: Locator, below: Locator) {
  const [a, m, b] = [(await above.boundingBox())!, (await middle.boundingBox())!, (await below.boundingBox())!];
  expect(m.y).toBeGreaterThanOrEqual(a.y + a.height - 1);
  expect(b.y).toBeGreaterThanOrEqual(m.y + m.height - 1);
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
    const inMain = page.getByRole("main").getByText(DATA.overview.title);       // the tab title is also read out, outside the page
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

/** A module that has a marked concept whose prerequisite, in the same module, is not marked. Only the made-up data is sure to have one. */
function mixed(data: Data) {
  const only = interviewIds(data.overview);
  for (const stage of data.overview.stages) {
    const view = data.stages[stage.id]!;
    const byId = new Map(view.roadmap.concepts.map((c) => [c.slug, c]));
    for (const e of view.roadmap.edges) {
      const before = byId.get(e.source), after = byId.get(e.target);
      if (e.kind === "prerequisite" && before && after && before.module_id === after.module_id && only.has(after.id) && !only.has(before.id)) {
        return { stage, module: stage.modules.find((m) => m.id === after.module_id)!, before, after };
      }
    }
  }
  throw new Error("no such module");
}

const interviewButton = (page: Page) => page.getByRole("button", { name: /^Interview first · / });
const fullButton = (page: Page) => page.getByRole("button", { name: /^Full roadmap · / });

for (const [size, viewport] of Object.entries(SIZES)) {
  test(`the texts above the roadmap and a stage, sources and project folded, ${size}`, async ({ page }) => {
    const { stage } = hardest(DATA);
    for (const view of ["path", "graph"]) {
      await openCurated(page, DATA, viewport, `?view=${view}`);
      const about = page.getByRole("region", { name: "About this roadmap" });
      await expect(about.getByText("Curated roadmap", { exact: true })).toBeVisible();
      await expect(about).not.toContainText(/put together|the author|author's|generated/i);      // only the small tag says what it is
      const folded = size === "phone" && view === "graph";
      if (folded) {
        await expect(about.getByTestId("hours")).toBeHidden();
        expect((await page.locator(".react-flow").boundingBox())!.height).toBeGreaterThan(viewport.height / 2);
        await about.getByText("Hours and sources").click();
      }
      await expect(about.getByTestId("hours")).toContainText(/About [\d,]+ h: videos and practice/);
      await expect(about.getByTestId("total-estimate")).toContainText(`Estimate, with reading and revision: ${DATA.overview.author_hours!.toLocaleString("en-US")} h.`);
      await expect(page.getByTestId("total-estimate")).toHaveCount(1);
      const source = about.getByRole("link", { name: DATA.overview.sources[0]!.title });
      await expect(source).toBeHidden();
      await about.getByText(/^Sources/).click();
      await expect(source).toBeVisible();
      await shot(page, `${size}-4-roadmap-about-${view}`);
      expect(await noSideScroll(page)).toBe(true);
    }
    for (const view of ["path", "graph"]) {
      await openCurated(page, DATA, viewport, `?view=${view}&stage=${stage.id}`);
      const about = page.getByRole("region", { name: "About this stage" });
      if (size === "phone" && view === "graph") {
        expect((await page.locator(".react-flow").boundingBox())!.height).toBeGreaterThan(viewport.height / 2);
        await about.getByText(/^About this stage: /).click();
      }
      await expect(about).toContainText(stage.outcome.slice(0, 40));
      await expect(about.getByTestId("hours")).toContainText("stage project included");
      await expect(page.getByTestId("total-estimate")).toHaveCount(0);           // a stage shows only the computed hours
      const expected = about.getByText("Expected result", { exact: true });
      await expect(expected).toBeHidden();
      await about.getByText(/^Project: /).click();
      await expect(expected).toBeVisible();
      await expect(about.getByText(stage.project!.expected_result!.slice(0, 40))).toBeHidden();
      await shot(page, `${size}-4-stage-project-${view}`);
      expect(await noSideScroll(page)).toBe(true);
    }
  });

  test(`a concept's texts, with answers, results and hints hidden until clicked, ${size}`, async ({ page }) => {
    const only = interviewIds(DATA.overview);
    const { stage } = hardest(DATA);
    const view = DATA.stages[stage.id]!;
    // a concept with code in its practice if there is one, else any with practice and a question
    const full = view.roadmap.concepts.filter((c) => view.extras[c.slug]!.practice.length && c.interview_questions[0]?.strong_answer_includes.length);
    const concept = full.find((c) => view.extras[c.slug]!.practice.some((p) => /\n\s*(def |class |import |create )/.test(p.instructions))) ?? full.find((c) => only.has(c.id)) ?? full[0]!;
    const extra = view.extras[concept.slug]!;
    const theModule = stage.modules.find((m) => m.id === concept.module_id)!;
    const answer = concept.interview_questions[0]!.strong_answer_includes[0]!;

    await openCurated(page, DATA, viewport, `?view=path&stage=${stage.id}&module=${theModule.id}`);
    const card = page.getByRole("listitem").filter({ has: page.getByRole("heading", { level: 3, name: concept.title, exact: true }) }).first();
    await expect(card).toContainText(`priority: ${extra.priority}`);
    // the description stands under the title and above the video, without anything having to be opened
    const inCard = card.getByText(concept.description, { exact: true });
    await expect(inCard).toBeVisible();
    await expectBetween(card.getByRole("heading", { level: 3, name: concept.title, exact: true }), inCard, card.getByRole("list", { name: "Resources" }));
    await expect(card.getByRole("heading", { name: "Why it matters" })).toBeHidden();
    await card.getByText("Why it matters, practice and interview questions").click();
    for (const name of ["Why it matters", "How it relates", "Key terms", "Practice", "Interview questions"]) await expect(card.getByRole("heading", { name, exact: true })).toBeVisible();
    await expect(card.getByText(answer, { exact: true })).toBeHidden();
    await card.getByText("Practice", { exact: true }).evaluate((e) => e.scrollIntoView());
    await shot(page, `${size}-5-concept-path-folded`);
    for (const fold of await card.locator("details details > summary").all()) await fold.click();
    await expect(card.getByText(answer, { exact: true })).toBeVisible();
    await shot(page, `${size}-5-concept-path-opened`);
    expect(await noSideScroll(page)).toBe(true);

    await openCurated(page, DATA, viewport, `?view=graph&stage=${stage.id}&module=${theModule.id}&concept=${concept.slug}`);
    const panel = page.getByRole("complementary", { name: `Details: ${concept.title}` });
    if (size === "phone") await panel.getByRole("button", { name: "Show more" }).click();
    await expect(panel).toContainText(`priority: ${extra.priority}`);
    await expectBetween(panel.getByRole("heading", { level: 2 }), panel.getByText(concept.description, { exact: true }), panel.getByRole("list", { name: "Resources" }));
    for (const name of ["Why it matters", "How it relates", "Needs first", "Unlocks", "Practice", "Interview questions"]) await expect(panel.getByRole("heading", { name, exact: true })).toHaveCount(1);
    await expect(panel.getByText(answer, { exact: true })).toBeHidden();
    await shot(page, `${size}-5-concept-panel`);
    await panel.getByRole("heading", { name: "Practice", exact: true }).evaluate((e) => e.scrollIntoView());
    await shot(page, `${size}-5-concept-panel-practice`);
    await panel.getByText("A strong answer includes").first().click();
    await expect(panel.getByText(answer, { exact: true })).toBeVisible();
    expect(await noSideScroll(page)).toBe(true);
  });

  test(`a note is headed "In short", and the legend says only "Note only", ${size}`, async ({ page }) => {
    const found = DATA.overview.stages.flatMap((stage) => DATA.stages[stage.id]!.steps.filter((x) => x.fallback.some((f) => f.kind === "note")).map((step) => ({ stage, step })))[0]!;
    const { stage, step } = found;
    await openCurated(page, DATA, viewport, `?view=graph&stage=${stage.id}&module=${step.module_id}&concept=${step.concept_slug}`);
    const resources = page.getByRole("complementary", { name: `Details: ${step.concept_title}` }).getByRole("list", { name: "Resources" });
    const note = resources.getByRole("listitem").filter({ hasText: "In short" });
    await expect(note).toHaveCount(1);
    await expect(note.locator("svg.lucide-file")).toHaveCount(1);
    await expect(page.getByText("Written for this roadmap")).toHaveCount(0);
    if (size === "laptop") await expect(page.getByRole("list", { name: "Legend", includeHidden: true }).getByRole("listitem", { includeHidden: true }).filter({ hasText: "Note only" })).toHaveText("Note only");
  });

  test(`"Needs first" is inside the module's card, and each part goes its own way, ${size}`, async ({ page }) => {
    const { stage } = hardest(DATA);
    const needs = moduleNeeds(DATA.overview, DATA.overview.stages.find((s) => s.id === stage.id)!);
    const [moduleId, first] = [...needs.entries()].find(([, n]) => n.length)!;
    const number = stage.modules.findIndex((m) => m.id === moduleId) + 1;
    await openCurated(page, DATA, viewport, `?view=path&stage=${stage.id}`);
    const open = page.getByRole("button", { name: new RegExp(`^Open module ${number}:`) });
    const card = page.getByRole("listitem").filter({ has: open });
    const chip = card.getByRole("button").nth(1);
    const [outer, inner] = [(await card.boundingBox())!, (await chip.boundingBox())!];
    expect(inner.y + inner.height).toBeLessThanOrEqual(outer.y + outer.height);
    expect(inner.x + inner.width).toBeLessThanOrEqual(outer.x + outer.width);
    const titles = DATA.overview.stages.flatMap((s) => s.modules);
    await chip.click();                                                        // the chip, not the card under it
    await expect(heading(page)).toHaveText(titles.find((m) => m.id === first[0]!.moduleId)!.title);
    await page.goBack();
    const box = (await card.boundingBox())!;
    await page.mouse.click(box.x + box.width - 12, box.y + box.height - 6);    // an empty corner of the card opens the module
    await expect(heading(page)).toHaveText(titles.find((m) => m.id === moduleId)!.title);
  });

  test(`pictures of the Interview first list, ${size}`, async ({ page }) => {
    const only = interviewIds(DATA.overview);
    const { stage, biggest } = hardest(DATA);
    await openCurated(page, DATA, viewport, "?view=path");
    await interviewButton(page).click();
    await shot(page, `${size}-6-interview-stages-path`);
    for (const view of ["path", "graph"]) {
      await openCurated(page, DATA, viewport, `?view=${view}&stage=${stage.id}`);
      await shot(page, `${size}-6-interview-modules-${view}`);
      await openCurated(page, DATA, viewport, `?view=${view}&stage=${stage.id}&module=${biggest.id}`);
      if (view === "path") await expect(page.getByRole("checkbox")).toHaveCount(biggest.concept_ids.filter((id) => only.has(id)).length);
      await shot(page, `${size}-6-interview-concepts-${view}`);
      expect(await noSideScroll(page)).toBe(true);
    }
  });

  test(`Interview first shows only the marked concepts, is remembered, and shares the ticks, ${size}`, async ({ page }) => {
    const data = madeUp();
    const only = interviewIds(data.overview);
    const { stage, module, before, after } = mixed(data);
    const total = conceptCount(data.overview);
    const inModule = module.concept_ids.filter((id) => only.has(id));
    await openCurated(page, data, viewport, "?view=path");
    await expect(interviewButton(page)).toHaveText(`Interview first · ${only.size}`);
    await expect(fullButton(page)).toHaveText(`Full roadmap · ${total}`);
    await expect(fullButton(page)).toHaveAttribute("aria-pressed", "true");
    await interviewButton(page).focus();
    await page.keyboard.press("Enter");
    await expect(interviewButton(page)).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByTestId("progress-line")).toContainText(`0 of ${only.size} concepts done`);
    await expect(page.getByTestId("hours")).toContainText("Interview first");
    await expect(page.getByRole("button", { name: /^Open stage / })).toHaveCount(stageCards(data.overview, only).length);

    await openCurated(page, data, viewport, `?view=path&stage=${stage.id}`);        // a new visit: the choice is still there
    await expect(interviewButton(page)).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("button", { name: /^Open module / })).toHaveCount(moduleCards(data.overview, stage, only).length);
    await page.getByRole("tab", { name: "Graph" }).click();
    await expect(page.locator(".react-flow__node-card")).toHaveCount(moduleCards(data.overview, stage, only).length);

    await openCurated(page, data, viewport, `?view=path&stage=${stage.id}&module=${module.id}`);
    await expect(page.getByRole("checkbox")).toHaveCount(inModule.length);
    const titles = await page.getByRole("heading", { level: 3 }).allTextContents();
    const inFileOrder = data.stages[stage.id]!.steps.filter((s) => s.module_id === module.id && only.has(s.concept_id)).sort((a, b) => a.position - b.position);
    expect(titles).toEqual(inFileOrder.map((s) => s.concept_title));
    const card = page.getByRole("listitem").filter({ has: page.getByRole("heading", { level: 3, name: after.title, exact: true }) }).first();
    await expect(card.getByRole("button", { name: `${before.title} (not in Interview first)` })).toBeVisible();
    await shot(page, `${size}-7-outside-need-path`);
    await card.locator("label").click();
    await expect(card.getByRole("checkbox")).toBeChecked();
    await fullButton(page).click();                                              // the same tick in the full roadmap
    await expect(page.getByRole("checkbox")).toHaveCount(module.concept_ids.length);
    await expect(page.getByRole("checkbox", { name: `Mark ${after.title} as done` })).toBeChecked();
    await interviewButton(page).click();

    await page.getByRole("tab", { name: "Graph" }).click();
    await expect(page.locator(".react-flow__node-concept")).toHaveCount(inModule.length);
    await shot(page, `${size}-7-outside-need-graph`);
    await page.getByRole("button", { name: new RegExp(`^${after.title.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")},`) }).focus();
    await page.keyboard.press("Enter");
    const panel = page.getByRole("complementary", { name: `Details: ${after.title}` });
    if (size === "phone") await panel.getByRole("button", { name: "Show more" }).click();
    // following a need that is outside the list opens the full roadmap there; Back returns to the chosen list
    await panel.getByRole("button", { name: `${before.title} (not in Interview first)` }).click();
    await expect(page.getByRole("complementary", { name: `Details: ${before.title}` })).toBeVisible();
    await expect(fullButton(page)).toHaveAttribute("aria-pressed", "true");
    await expect(page).toHaveURL(/list=all/);
    await page.goBack();
    await expect(interviewButton(page)).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator(".react-flow__node-concept")).toHaveCount(inModule.length);
    expect(await noSideScroll(page)).toBe(true);
  });
}

test("a module with nothing marked says so, and a file that marks nothing has no switch", async ({ page }) => {
  const data = madeUp();
  const stage = data.overview.stages[0]!, empty = stage.modules[1]!;            // the made-up second module has no marks
  await openCurated(page, data, SIZES.laptop, `?view=path&stage=${stage.id}&module=${empty.id}`);
  await interviewButton(page).click();
  await expect(page.getByText("Nothing here is marked Interview first.")).toBeVisible();
  await page.getByRole("button", { name: "Show the full roadmap" }).click();
  await expect(page.getByRole("checkbox")).toHaveCount(empty.concept_ids.length);

  for (const s of data.overview.stages) for (const m of s.modules) m.interview_ids = [];
  await openCurated(page, data, SIZES.laptop, "?view=path");
  await expect(page.getByRole("button", { name: /^Open stage 1:/ })).toBeVisible();
  await expect(page.getByRole("group", { name: "Which concepts" })).toHaveCount(0);
});
