/**
 * 17-samples.spec.ts - the "Sample roadmaps" page: how every menu reaches it (signed out, signed in, laptop, phone), its two cards, the way back
 * from each sample roadmap, the home page's buttons, and the page while the curated roadmap is not public. Also the buttons on other screens that
 * lead here (sign-in, empty "My roadmaps", invite-only card) and "Sign in" on the home page, which only a signed-out visitor is offered.
 * API mocked, nothing reaches a server.
 * Pictures go to SAMPLE_SHOTS (default test-output/samples/). With CURATED_DATA set, saved signed-out answers of the server are drawn.
 */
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

/** The public API of both roadmaps. The sample's routes are added after `serve`, so they are asked first. */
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
const back = (page: Page, size: string) => page.getByRole("link", { name: size === "phone" ? "Samples" : "Sample roadmaps", exact: true }).last();

/** From a page of the app (not the home page), by its top bar. */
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
      if (size === "phone") await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Sample roadmaps" })).toBeHidden();   // the menu closed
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
      expect(a.height).toBeGreaterThan(b.height);
      expect(await page.getByRole("main").innerText()).not.toMatch(AUTHORSHIP);
      expect(await noSideScroll(page)).toBe(true);
      await shot(page, `${tag}-3-choice`);
      await shot(page, `${tag}-3-choice-full`, true);

      // the whole card is the link, not only its button
      await curatedCard(page).click({ position: { x: 30, y: 30 } });
      await expect(page).toHaveURL(new RegExp(`/c/${CURATED_ID}$`));
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(DATA.overview.title);
      await expect(back(page, size)).toBeVisible();
      await shot(page, `${tag}-4-curated`);
      // two levels down the way back is still there
      const stage = DATA.overview.stages[0]!;
      await page.goto(`/c/${CURATED_ID}?view=path&stage=${stage.id}&module=${stage.modules[0]!.id}`);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(stage.modules[0]!.title);
      expect(await noSideScroll(page)).toBe(true);
      await back(page, size).click();
      await expect(title(page)).toBeVisible();

      await ragCard(page).click({ position: { x: 30, y: 30 } });
      await expect(page).toHaveURL(new RegExp(`/r/${SAMPLE_ID}$`));
      await expect(back(page, size)).toBeVisible();
      // the roadmap is drawn; a phone leaves out the label in the bar, which the banner and the list already say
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
      const banner = page.locator("header").first();                                  // the home page's top bar sits inside <main>
      const account = banner.getByLabel(/^Account menu for /);
      // wait until the page knows who is here, or "no Sign in link" would pass simply because nothing is drawn yet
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
      await expect(page.getByRole("status")).toHaveCount(0);                              // the waiting box is gone
      const cards = page.getByRole("main").getByRole("article");
      await expect(cards).toHaveCount(1);
      await expect(page.getByRole("alert").filter({ hasText: /./ })).toHaveCount(0);
      expect(await page.getByRole("main").innerText()).not.toContain("Curated");
      await expect(page).toHaveURL(/\/samples$/);                                          // not sent to sign in
      if (why === "private (401)" && who === "signed out") await shot(page, "phone-signed-out-7-unpublished", true);
      expect(errors).toEqual([]);
    });
  }
}
