import { test, expect, type Page } from "@playwright/test";
import { publicPath } from "../samplePath";

const SHOTS = "../test-output/screens";

async function scrollThrough(page: Page) {
  const height = await page.evaluate(() => document.body.scrollHeight);
  for (let y = 0; y < height; y += 500) { await page.evaluate((v) => window.scrollTo(0, v), y); await page.waitForTimeout(90); }
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(700);
}

async function open(page: Page) {
  await page.route("**:8000/**", (r) => r.abort());
  await page.route(`**/roadmaps/${publicPath.roadmap_id}/path`, (r) => r.fulfill({ json: publicPath }));
  await page.route("**/health", (r) => r.fulfill({ json: { status: "ok", commit: "642eee7abc", dirty: false, fingerprint: "x" } }));
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Learn exactly what interviewers ask");
}

test("desktop landing page: sections, real graph in the hero, real content", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await open(page);
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "How it works" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Build your roadmap" }).first()).toHaveAttribute("href", "/new");
  await expect(page.getByRole("link", { name: "Try the sample" }).first()).toHaveAttribute("href", /\/r\/95b3e170/);
  await expect(page.getByText("Stop tutorial hell")).toBeVisible();
  await expect(page.locator(".react-flow__node-concept").first()).toBeVisible({ timeout: 15000 });
  await expect(page.getByText("Tokenization example", { exact: true })).toBeVisible();
  await expect(page.locator("#how button[title*=\"has video\"]")).toHaveCount(1);
  await expect(page.getByText("Example channel \u00b7 0:15\u20131:15")).toBeVisible();
  await expect(page.getByText("20%", { exact: true })).toBeVisible();
  await expect(page.getByText("1 minute of video for 1 concept, cut from 1 video totaling 5 min.")).toBeVisible();
  for (const h of ["From your goal to the exact minutes", "Measured on our own data", "Built to be read", "Your interview is coming. Study the minutes that matter."]) await expect(page.getByRole("heading", { name: h })).toBeVisible();
  await expect(page.getByRole("link", { name: "Open the sample" })).toHaveAttribute("href", /\/r\/95b3e170/);
  const accentish = await page.evaluate(() => [...document.querySelectorAll("body *")].filter((e) => /rgb\((61, 123, 255|106, 166, 255|156, 194, 255|90, 160, 255)\)/.test(getComputedStyle(e).color + getComputedStyle(e).backgroundColor + getComputedStyle(e).borderColor)).length);
  expect(accentish).toBe(0);
  await expect(page.getByText("Source:")).toHaveCount(4);
  await expect(page.getByText(/testimonial|\u201c/i)).toHaveCount(0);
  const h1 = await page.getByRole("heading", { level: 1 }).evaluate((e) => { const c = getComputedStyle(e); return { size: c.fontSize, weight: c.fontWeight, ls: c.letterSpacing, bgclip: c.backgroundClip || "" }; });
  expect(h1).toMatchObject({ size: "72px", weight: "400" });
  expect(h1.bgclip).not.toBe("text");
  await expect(page.getByRole("status").filter({ hasText: "Server online" })).toBeVisible();
  await page.waitForTimeout(1200);
  await page.screenshot({ path: `${SHOTS}/07-landing-hero-desktop.png` });
  await page.locator("figure").first().scrollIntoViewIfNeeded();
  await page.waitForTimeout(1200);
  await page.locator("figure").first().screenshot({ path: `${SHOTS}/07-landing-hero-graph-desktop.png` });
  await scrollThrough(page);
  await page.screenshot({ path: `${SHOTS}/07-landing-desktop-full.png`, fullPage: true });
});

for (const width of [1440, 390]) {
  test(`video details keep the landing page in place at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.route("**:8000/**", (r) => r.abort());
    const path = structuredClone(publicPath);
    const video = path.steps.flatMap((step) => Object.values(step.videos))[0]!;
    video.title = "A long example title ".repeat(8);
    video.channel_title = "Example channel ".repeat(4);
    const pending = Promise.withResolvers<void>();
    await page.route(`**/roadmaps/${path.roadmap_id}/path`, async (route) => {
      await pending.promise;
      await route.fulfill({ json: path });
    });
    await page.goto("/");
    await expect(page.getByRole("link", { name: "Build your roadmap" }).first()).toBeVisible();
    await expect(page.getByText("Text Cleaning and Tokenization Basics", { exact: true })).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const positions = () => page.locator("#how h3, #numbers-title, section[aria-labelledby=numbers-title] h3, main section")
      .evaluateAll((elements) => elements.map((element) => {
        const { top, height } = element.getBoundingClientRect();
        return [top, height];
      }));
    const before = await positions();
    pending.resolve();
    await expect(page.getByText(/A long example title/)).toBeVisible();
    await expect(page.getByText("20%", { exact: true })).toBeVisible();
    expect(await positions()).toEqual(before);
  });
}

test("the curriculum stays visible during a ten-second delay and after the timeout", async ({ page }) => {
  await page.route("**:8000/**", (route) => route.abort());
  const url = `**/roadmaps/${publicPath.roadmap_id}/path`;
  await page.route(url, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 10_000));
    await route.fulfill({ json: publicPath });
  });
  const failed = page.waitForEvent("requestfailed", { predicate: (request) => request.url().endsWith(`/${publicPath.roadmap_id}/path`), timeout: 9000 });
  await page.goto("/");
  const fallback = page.getByText("Text Cleaning and Tokenization Basics", { exact: true });
  await expect(fallback).toBeVisible();
  await expect(page.getByText("concepts in the sample roadmap", { exact: true })).toBeVisible();
  await failed;
  await expect(fallback).toBeVisible();
  await expect(page.getByText("Tokenization example")).toHaveCount(0);
});

test("the curriculum stays visible when the public path is unavailable", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**:8000/**", (r) => r.fulfill({ status: 503 }));
  const response = page.waitForResponse(`**/roadmaps/${publicPath.roadmap_id}/path`);
  await page.goto("/");
  expect((await response).status()).toBe(503);
  await expect(page.getByRole("list", { name: "Modules in the sample roadmap" }).getByRole("listitem")).toHaveCount(6);
  await expect(page.locator("#how .react-flow__node-concept")).toHaveCount(5);
  await expect(page.getByText("Text Cleaning and Tokenization Basics", { exact: true })).toBeVisible();
  await expect(page.getByText("concepts in the sample roadmap", { exact: true })).toBeVisible();
  await expect(page.getByText("Tokenization example")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("phone landing page: nothing overflows sideways, menu works", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  await expect(page.locator(".react-flow__node-concept").first()).toBeVisible({ timeout: 15000 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  await page.waitForTimeout(1200);
  await page.screenshot({ path: `${SHOTS}/07-landing-hero-phone.png` });
  await page.getByText("Menu", { exact: true }).click();
  await expect(page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Settings" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/07-landing-menu-phone.png` });
  await page.keyboard.press("Escape");
  await page.locator("figure").first().scrollIntoViewIfNeeded();
  await page.waitForTimeout(900);
  await page.locator("figure").first().screenshot({ path: `${SHOTS}/07-landing-hero-graph-phone.png` });
  await page.locator("#how .react-flow").first().scrollIntoViewIfNeeded();
  await page.waitForTimeout(900);
  await page.locator("#how .react-flow").first().screenshot({ path: `${SHOTS}/07-landing-step2-graph-phone.png` });
  await page.getByText("Menu", { exact: true }).click();
  await scrollThrough(page);
  await page.screenshot({ path: `${SHOTS}/07-landing-phone-full.png`, fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
});

test("reduced motion: content is visible at once with no animation wrappers", async ({ browser }) => {
  const context = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  await open(page);
  await expect(page.getByRole("heading", { name: "Built to be read" })).toBeVisible();
  const hidden = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>("main *, body > div *")].filter((e) => {
    const style = getComputedStyle(e);
    return style.visibility === "visible" && style.opacity === "0" && e.offsetHeight > 0;
  }).map((e) => e.className));
  expect(hidden).toEqual([]);
  await context.close();
});

test("the demo checkbox on the path card toggles", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await open(page);
  const box = page.getByRole("checkbox", { name: /as done \(demo\)/ });
  await box.scrollIntoViewIfNeeded();
  await expect(box).toHaveAttribute("aria-checked", "true");
  await box.click();
  await expect(box).toHaveAttribute("aria-checked", "false");
});
