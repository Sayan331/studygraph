/**
 * 06-landing.spec.ts - the landing page: sections, real content, no horizontal overflow on a phone, motion off under reduced-motion, and
 * full-page pictures for the maintainer's review (desktop and phone). /health is mocked so the picture does not depend on the API.
 */
import { test, expect, type Page } from "@playwright/test";

const SHOTS = "../test-output/screens";

async function scrollThrough(page: Page) {
  const height = await page.evaluate(() => document.body.scrollHeight);
  for (let y = 0; y < height; y += 500) { await page.evaluate((v) => window.scrollTo(0, v), y); await page.waitForTimeout(90); }
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(700);
}

async function open(page: Page) {
  await page.route("**/health", (r) => r.fulfill({ json: { status: "ok", commit: "642eee7abc", dirty: false, fingerprint: "x" } }));
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Learn exactly what interviewers ask");
}

test("desktop landing page: sections, real graph in the hero, real content", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await open(page);
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "How it works" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Build your roadmap" }).first()).toHaveAttribute("href", "/new");
  await expect(page.getByRole("link", { name: "Try the sample" }).first()).toHaveAttribute("href", /\/r\/b03300fa/);
  await expect(page.getByText("Stop tutorial hell")).toBeVisible();
  await expect(page.locator(".react-flow__node-concept").first()).toBeVisible({ timeout: 15000 });   // the real graph component
  await expect(page.getByText("Let's build the GPT Tokenizer").first()).toBeVisible();                           // step 3 card
  await expect(page.getByText("0:00–4:03").first()).toBeVisible();
  for (const h of ["From a goal to the exact minutes, in four steps", "Real numbers, measured on our own data", "Sample roadmaps", "Under the hood"]) await expect(page.getByRole("heading", { name: h })).toBeVisible();
  await expect(page.getByText("Coming soon").first()).toBeVisible();
  await expect(page.getByText("Source:")).toHaveCount(4);                                                       // every number says where it comes from
  await expect(page.getByText(/testimonial|\u201c/i)).toHaveCount(0);                                            // no invented quotes
  await expect(page.getByRole("status").filter({ hasText: "Server online" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/07-landing-hero-desktop.png` });
  await page.waitForTimeout(900);
  await page.locator("figure").first().screenshot({ path: `${SHOTS}/07-landing-hero-graph-desktop.png` });
  await scrollThrough(page);
  await page.screenshot({ path: `${SHOTS}/07-landing-desktop-full.png`, fullPage: true });
});

test("phone landing page: nothing overflows sideways, menu works", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  await expect(page.locator(".react-flow__node-concept").first()).toBeVisible({ timeout: 15000 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  await page.getByText("Menu", { exact: true }).click();
  await expect(page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Settings" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/07-landing-hero-phone.png` });
  await page.keyboard.press("Escape");
  await page.locator("figure").first().scrollIntoViewIfNeeded();
  await page.waitForTimeout(900);                                                  // let the fade-in finish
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
  await expect(page.getByRole("heading", { name: "Under the hood" })).toBeVisible();
  const hidden = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>("main *, body > div *")].filter((e) => getComputedStyle(e).opacity === "0" && e.offsetHeight > 0).length);
  expect(hidden).toBe(0);                                                                                       // nothing waits for a scroll animation
  await context.close();
});

test("the demo checkbox on the path card toggles", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await open(page);
  const box = page.getByRole("checkbox", { name: /as done \(demo\)/ });
  await box.scrollIntoViewIfNeeded();
  await box.check();
  await expect(box).toBeChecked();
});
