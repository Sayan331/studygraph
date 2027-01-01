import { expect, test, type Page, type Route } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { load } from "./curatedMocks";
import { CURATED_ID, publicData, serve } from "./publicMocks";
import { shortTitle } from "../../lib/curated";

const DIR = process.env.SAMPLE_SHOTS ?? "../test-output/samples";
const SIZES = { laptop: { width: 1366, height: 768 }, phone: { width: 390, height: 844 } };
const SAMPLE_ID = "95b3e170-6f94-41ab-bd98-c7fd4907548c";
const OWN_ID = "77777777-0000-4000-8000-000000000001";
const read = (file: string) => JSON.parse(fs.readFileSync(path.join(__dirname, "../../lib/sample", file), "utf-8"));
const sample = { ...read("roadmap.json"), is_sample: true };
const samplePath = read("path.json");
const DATA = publicData(load());
const NAME = shortTitle(DATA.overview.title);
const CONCEPTS = DATA.overview.stages.flatMap((s) => s.modules).reduce((n, m) => n + m.concept_ids.length, 0);
const AUTHORSHIP = /put together|by the author|author's|not generated|generated|AI help|not (been )?checked|unchecked|StudyGraph (made|built|wrote)/i;

type Options = { signedInAs?: boolean; overview?: (route: Route) => Promise<void> };

async function open(page: Page, viewport: { width: number; height: number }, options: Options = {}): Promise<string[]> {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.emulateMedia({ reducedMotion: "reduce" });
  await serve(page, DATA, viewport, { overview: options.overview, signedInAs: options.signedInAs });
  await page.route((url) => url.port === "8000" && url.pathname.includes(SAMPLE_ID), (route) =>
    route.fulfill({ json: new URL(route.request().url()).pathname.endsWith("/path") ? samplePath : sample }));
  await page.route((url) => url.port === "8000" && url.pathname.includes(OWN_ID), (route) =>
    route.fulfill({ json: new URL(route.request().url()).pathname.endsWith("/path") ? samplePath : { ...sample, id: OWN_ID, is_sample: false } }));
  return errors;
}

const noSideScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const shot = async (page: Page, name: string, fullPage = false) => { await page.waitForTimeout(700); await page.screenshot({ path: `${DIR}/${name}.png`, fullPage }); };
const title = (page: Page) => page.getByRole("heading", { level: 1, name: "Sample roadmaps" });
const curatedCard = (page: Page) => page.getByRole("article", { name: NAME });
const ragCard = (page: Page) => page.getByRole("article", { name: "RAG" });
const moduleNames = [...sample.modules].sort((a, b) => a.position - b.position).map((m) => m.title);
const ragModules = (page: Page) => ragCard(page).locator('ol[aria-label="Modules"]');
const back = (page: Page, size: string) => page.getByRole("link", { name: size === "phone" ? "Samples" : "Sample roadmaps", exact: true }).last();

async function byAppMenu(page: Page, size: string) {
  if (size === "phone") await page.getByRole("banner").getByLabel("Menu", { exact: true }).click();
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Sample roadmaps" }).click();
}

for (const [size, viewport] of Object.entries(SIZES)) {
  for (const who of ["signed out", "signed in"]) {
    test(`every menu leads to the choice, ${size}, ${who}`, async ({ page }) => {
      const errors = await open(page, viewport, { signedInAs: who === "signed in" });
      const tag = `${size}-${who.replace(" ", "-")}`;

      await page.goto("/");
      if (size === "phone") await page.getByText("Menu", { exact: true }).click();
      const top = page.getByRole("navigation", { name: size === "phone" ? "Menu" : "Main" }).getByRole("link", { name: "Sample roadmaps" });
      await expect(top).toHaveAttribute("href", "/samples");
      await shot(page, `${tag}-1-home-menu`);
      await top.click();
      await expect(title(page)).toBeVisible({ timeout: 30000 });

      await page.goto("/settings");
      await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
      if (size === "phone") {
        await page.getByRole("banner").getByLabel("Menu", { exact: true }).click();
        await shot(page, `${tag}-2-app-menu`);
        await page.getByRole("banner").getByLabel("Menu", { exact: true }).click();
      }
      await byAppMenu(page, size);
      await expect(title(page)).toBeVisible({ timeout: 30000 });
      if (size === "phone") await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Sample roadmaps" })).toBeHidden();
      expect(await noSideScroll(page)).toBe(true);
      expect(errors).toEqual([]);
    });

    test(`two cards, each opens its roadmap, and the way back, ${size}, ${who}`, async ({ page }) => {
      test.setTimeout(120_000);
      const errors = await open(page, viewport, { signedInAs: who === "signed in" });
      const tag = `${size}-${who.replace(" ", "-")}`;
      await page.goto("/samples");
      await expect(page).toHaveTitle("Sample roadmaps · StudyGraph");
      const cards = page.getByRole("main").getByRole("article");
      await expect(cards).toHaveCount(2);
      await expect(cards.first()).toContainText("Curated roadmap");
      await expect(curatedCard(page)).toContainText(`${DATA.overview.stages.length} stages · ${CONCEPTS} concepts`);
      await expect(cards.last()).toContainText("Sample roadmap");
      await expect(ragCard(page)).toContainText(`${sample.concepts.length} concepts in ${sample.modules.length} modules`);
      const [a, b] = [(await curatedCard(page).boundingBox())!, (await ragCard(page).boundingBox())!];
      expect(a.y).toBeLessThan(b.y);
      if (size === "laptop") expect(a.height).toBeGreaterThan(b.height);
      await expect(curatedCard(page).locator('ol[aria-label="Stages"]')).toBeVisible({ visible: size === "laptop" });
      const modules = ragModules(page);
      await expect(modules.locator("li > span:first-child")).toHaveText(moduleNames.map((_, i) => String(i + 1)));
      await expect(modules.locator("li > span:last-child")).toHaveText(moduleNames);
      await expect(modules).toBeVisible();
      for (const part of ["h2", "h2 + p", "li > span:first-child", "a", "a > span"]) {
        const classes = async (card: ReturnType<typeof ragCard>) => card.locator(part).first().getAttribute("class");
        expect(await classes(ragCard(page)), part).toBe(await classes(curatedCard(page)));
      }
      expect(await ragCard(page).getAttribute("class")).toBe(await curatedCard(page).getAttribute("class"));
      await expect(ragCard(page).getByRole("link", { name: "Open the sample" }).locator("span")).toHaveClass(/btn-primary/);
      expect(await page.getByRole("main").innerText()).not.toMatch(AUTHORSHIP);
      expect(await noSideScroll(page)).toBe(true);
      await shot(page, `${tag}-3-choice`);
      await shot(page, `${tag}-3-choice-full`, true);

      await curatedCard(page).click({ position: { x: 30, y: 30 } });
      await expect(page).toHaveURL(new RegExp(`/c/${CURATED_ID}$`));
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(DATA.overview.title);
      await expect(back(page, size)).toBeVisible();
      await shot(page, `${tag}-4-curated`);
      const stage = DATA.overview.stages[0]!;
      await page.goto(`/c/${CURATED_ID}?view=path&stage=${stage.id}&module=${stage.modules[0]!.id}`);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(stage.modules[0]!.title);
      expect(await noSideScroll(page)).toBe(true);
      await back(page, size).click();
      await expect(title(page)).toBeVisible();

      await ragCard(page).click({ position: { x: 30, y: 30 } });
      await expect(page).toHaveURL(new RegExp(`/r/${SAMPLE_ID}$`));
      await expect(back(page, size)).toBeVisible();
      if (size === "phone") await expect(page.getByText("RAG path", { exact: true })).toBeVisible({ timeout: 20000 });
      else await expect(page.getByText(`${sample.concepts.length} concepts · ${sample.modules.length} modules`)).toBeVisible({ timeout: 20000 });
      expect(await noSideScroll(page)).toBe(true);
      await shot(page, `${tag}-5-rag`);
      await back(page, size).click();
      await expect(title(page)).toBeVisible();
      expect(errors).toEqual([]);
    });
  }

  test(`old links open the RAG sample directly, and a private roadmap has no way back to the samples, ${size}`, async ({ page }) => {
    await open(page, viewport);
    await page.goto(`/r/${SAMPLE_ID}`);
    await expect(page.getByRole("tab", { name: "Path" })).toBeVisible({ timeout: 20000 });
    await expect(page).toHaveURL(new RegExp(`/r/${SAMPLE_ID}$`));
    await page.goto(`/r/${OWN_ID}`);
    await expect(page.getByRole("tab", { name: "Path" })).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole("main").locator('a[href="/samples"]')).toHaveCount(0);
  });

  test(`the home page's buttons and footer, ${size}`, async ({ page }) => {
    await open(page, viewport);
    await page.goto("/");
    const actions = page.getByTestId("hero-actions");
    await expect(actions.getByRole("link", { name: `Open the ${NAME} roadmap` })).toHaveAttribute("href", `/c/${CURATED_ID}`);
    await expect(actions.getByRole("link", { name: "Try the RAG sample" })).toHaveAttribute("href", `/r/${SAMPLE_ID}`);
    const footer = page.getByRole("navigation", { name: "Footer" }).getByRole("link", { name: "Sample roadmaps" });
    await expect(footer).toHaveAttribute("href", "/samples");
    await expect(page.getByRole("link", { name: "Sample roadmap", exact: true })).toHaveCount(0);
    await footer.scrollIntoViewIfNeeded();
    await shot(page, `${size}-6-footer`);
    const bottom = page.getByRole("link", { name: "Try the sample", exact: true });
    await expect(bottom).toHaveCount(1);
    await expect(bottom).toHaveAttribute("href", "/samples");
    await bottom.click();
    await expect(title(page)).toBeVisible({ timeout: 30000 });
  });
}

for (const [size, viewport] of Object.entries(SIZES)) {
  for (const who of ["signed out", "signed in"]) {
    test(`the home page offers "Sign in" only to someone signed out, ${size}, ${who}`, async ({ page }) => {
      const errors = await open(page, viewport, { signedInAs: who === "signed in" });
      await page.goto("/");
      const banner = page.locator("header").first();
      const account = banner.getByLabel(/^Account menu for /);
      if (who === "signed in") await expect(account).toBeVisible();
      else await expect(page.getByTestId("hero-actions").locator("..").getByRole("link", { name: "Sign in" })).toBeVisible();
      if (size === "phone") {
        await banner.getByText("Menu", { exact: true }).click();
        await expect(banner.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Settings" })).toBeVisible();
      }
      await expect(banner.getByRole("link", { name: "Sign in" })).toHaveCount(who === "signed in" ? 0 : 1);
      if (who === "signed out") await expect(banner.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/sign-in");
      await expect(account).toHaveCount(who === "signed in" ? 1 : 0);
      await shot(page, `${size}-${who.replace(" ", "-")}-8-home-account`);
      expect(await noSideScroll(page)).toBe(true);
      expect(errors).toEqual([]);
    });
  }

  const toSamples = async (page: Page, name: string) => {
    const link = page.getByRole("main").getByRole("link", { name: "See the sample roadmaps" });
    await expect(link).toHaveAttribute("href", "/samples");
    await expect(page.getByRole("main").getByRole("link", { name: /^Open the sample/ })).toHaveCount(0);
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-${name}`);
    await link.click();
    await expect(title(page)).toBeVisible({ timeout: 30000 });
    await expect(page.getByRole("main").getByRole("article")).toHaveCount(2);
  };

  test(`signed out, "My roadmaps" and "New roadmap" lead to sign-in, which offers the sample roadmaps, ${size}`, async ({ page }) => {
    const errors = await open(page, viewport);
    for (const from of ["/roadmaps", "/new"]) {
      await page.goto(from);
      await expect(page).toHaveURL(/\/sign-in\?next=/, { timeout: 30000 });
      await toSamples(page, `signed-out-9-sign-in${from.replace("/", "-")}`);
    }
    expect(errors).toEqual([]);
  });

  test(`signed in, the empty "My roadmaps" and the invite-only card offer the sample roadmaps, ${size}`, async ({ page }) => {
    const errors = await open(page, viewport, { signedInAs: true });
    await page.goto("/roadmaps");
    await expect(page.getByTestId("empty-roadmaps")).toBeVisible({ timeout: 30000 });
    await toSamples(page, "signed-in-10-empty-roadmaps");
    await page.goto("/new");
    await expect(page.getByRole("heading", { name: "StudyGraph is invite-only for now" })).toBeVisible({ timeout: 30000 });
    await toSamples(page, "signed-in-11-invite-only");
    expect(errors).toEqual([]);
  });
}

const underMouse = async (page: Page, x: number, y: number) => {
  await page.mouse.move(2, 2);
  await page.mouse.move(x, y, { steps: 5 });
  return page.evaluate(([px, py]) => new Promise<{ frames: number; seen: string[] }>((done) => {
    const seen = new Set<string>();
    const end = performance.now() + 1000;
    let frames = 0;
    const frame = () => {
      const el = document.elementFromPoint(px!, py!)!;
      seen.add(`${el.tagName} ${el.closest("a")?.getAttribute("href") ?? "outside the link"} ${getComputedStyle(el).cursor}`);
      frames++;
      if (performance.now() < end) requestAnimationFrame(frame);
      else done({ frames, seen: [...seen] });
    };
    requestAnimationFrame(frame);
  }), [x, y]);
};

test("the whole card stays one steady link under a still mouse", async ({ page }) => {
  test.setTimeout(120_000);
  const errors = await open(page, SIZES.laptop);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.goto("/samples");
  await expect(curatedCard(page)).toBeVisible({ timeout: 30000 });

  for (const card of [curatedCard(page), ragCard(page)]) {
    await card.evaluate((el) => el.scrollIntoView({ block: "center", behavior: "instant" }));
    const link = card.getByRole("link");
    const button = link.locator("span");
    const href = (await link.getAttribute("href"))!;
    const c = (await card.boundingBox())!;
    const h2 = (await card.locator("h2").boundingBox())!;
    const item = (await card.locator("li").first().boundingBox())!;
    const b = (await link.boundingBox())!;
    const middle = { x: c.x + c.width / 2, y: c.y + c.height / 2 };
    const blank: Record<string, [number, number]> = {
      "left edge": [c.x + 3, middle.y],
      "right edge": [c.x + c.width - 3, middle.y],
      "top edge": [middle.x, c.y + 3],
      "bottom edge": [middle.x, c.y + c.height - 3],
      "top left corner": [c.x + 12, c.y + 12],
      "top right corner": [c.x + c.width - 12, c.y + 12],
      "bottom left corner": [c.x + 12, c.y + c.height - 12],
      "bottom right corner": [c.x + c.width - 12, c.y + c.height - 12],
      "title": [h2.x + 20, h2.y + h2.height / 2],
      "list": [item.x + 40, item.y + item.height / 2],
      "beside the button": [b.x + b.width + 12, b.y + b.height / 2],
    };
    for (const [where, [x, y]] of Object.entries(blank)) {
      const { frames, seen } = await underMouse(page, x, y);
      expect(frames, where).toBeGreaterThan(30);
      expect(seen, `${href} ${where}`).toEqual([`A ${href} pointer`]);
      await expect(button, where).toHaveCSS("transform", "none");
    }
    for (const [where, x] of Object.entries({ "button middle": b.x + b.width / 2, "button edge": b.x + 2 })) {
      const { seen } = await underMouse(page, x, b.y + b.height / 2);
      expect(seen, `${href} ${where}`).toEqual([`SPAN ${href} pointer`]);
      await expect(button, where).toHaveCSS("transform", "matrix(1.04, 0, 0, 1.04, 0, 0)");
      for (const [property, value] of Object.entries({ transform: "none", scale: "none", translate: "none", filter: "none", "will-change": "auto", position: "static" })) {
        await expect(link, `${where} ${property}`).toHaveCSS(property, value);
      }
    }
  }
  expect(errors).toEqual([]);
});

test("keyboard focus outlines each card's button and Enter opens the roadmap", async ({ page }) => {
  await open(page, SIZES.laptop);
  for (const [card, url] of [[curatedCard(page), `/c/${CURATED_ID}`], [ragCard(page), `/r/${SAMPLE_ID}`]] as const) {
    await page.goto("/samples");
    await expect(curatedCard(page)).toBeVisible({ timeout: 30000 });
    const link = card.getByRole("link");
    for (let i = 0; i < 20 && !(await link.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press("Tab");
    await expect(link).toBeFocused();
    await expect(link).toHaveCSS("outline-style", "solid");
    const [outer, inner] = [(await link.boundingBox())!, (await link.locator("span").boundingBox())!];
    expect(inner).toEqual(outer);
    await expect(link.locator("span")).toHaveCSS("border-radius", "8px");
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(new RegExp(`${url}$`));
  }
});

test("the six RAG modules stay visible while the curated roadmap is slow", async ({ page }) => {
  await open(page, SIZES.phone, { overview: async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 10_000));
    await route.fulfill({ json: DATA.overview });
  } });
  await page.goto("/samples");
  await expect(page.getByRole("status")).toBeVisible();
  await expect(ragModules(page)).toBeVisible();
  await expect(ragModules(page).locator("li > span:last-child")).toHaveText(moduleNames);
  await expect(page.getByRole("status")).toHaveCount(0, { timeout: 9000 });
  await expect(ragModules(page)).toBeVisible();
});

const PRIVATE: Record<string, (route: Route) => Promise<void>> = {
  "private (401)": (route) => route.fulfill({ status: 401, json: { detail: "Please sign in to open this roadmap." } }),
  "not found (404)": (route) => route.fulfill({ status: 404, json: { detail: "Roadmap not found." } }),
  "server not answering": (route) => route.abort("connectionrefused"),
  "not flagged public": (route) => route.fulfill({ json: { ...DATA.overview, is_sample: false } }),
};

for (const [why, answer] of Object.entries(PRIVATE)) {
  for (const who of ["signed out", "signed in"]) {
    test(`while the curated roadmap is ${why}, only the RAG card shows, without an error, ${who}`, async ({ page }) => {
      const errors = await open(page, SIZES.phone, { overview: answer, signedInAs: who === "signed in" });
      await page.goto("/samples");
      await expect(ragCard(page)).toBeVisible();
      await expect(page.getByRole("status")).toHaveCount(0);
      await expect(ragModules(page)).toBeVisible();
      await expect(ragModules(page).locator("li > span:last-child")).toHaveText(moduleNames);
      const cards = page.getByRole("main").getByRole("article");
      await expect(cards).toHaveCount(1);
      await expect(page.getByRole("alert").filter({ hasText: /./ })).toHaveCount(0);
      expect(await page.getByRole("main").innerText()).not.toContain("Curated");
      await expect(page).toHaveURL(/\/samples$/);
      if (why === "private (401)" && who === "signed out") await shot(page, "phone-signed-out-7-unpublished", true);
      expect(errors).toEqual([]);
    });
  }
}
