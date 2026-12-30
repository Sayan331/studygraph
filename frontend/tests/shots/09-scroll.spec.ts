import { test, expect, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { signedIn } from "./auth";

const roadmap = JSON.parse(fs.readFileSync(path.join(__dirname, "../../lib/sample/roadmap.json"), "utf-8"));
const fullPath = JSON.parse(fs.readFileSync(path.join(__dirname, "../../lib/sample/path.json"), "utf-8"));
const ID = roadmap.id as string;
const last = [...fullPath.steps].sort((a, b) => {
  const order = (s: { module_id: string }) => roadmap.modules.find((m: { id: string }) => m.id === s.module_id).position;
  return order(a) - order(b) || a.position - b.position;
}).at(-1) as { concept_id: string; concept_title: string };

const many = Array.from({ length: 24 }, (_, i) => ({ id: `r${i}`, title: `Roadmap ${i + 1}`, topics: ["RAG"], status: "ready", created_at: "2026-12-20T10:00:00Z", modules: 6, prepared_modules: 2, concepts: 26, done: 3, percent: 12 }));
const model = { id: "gemini/fake", label: "Fake model", thinking: false, note: "", cost_hint: "" };
const models = { providers: { gemini: { default_cheap: model.id, default_strong: model.id, live_verified: true, models: [model] } }, thinking_levels: ["off"] };

const SIZES = { desktop: { width: 1440, height: 900 }, phone: { width: 390, height: 844 } };

async function mockApi(page: Page) {
  await signedIn(page);
  await page.route((url) => url.port === "8000", (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname;
    if (p === "/me") return route.fulfill({ json: { email: "ada@example.com", email_verified: true, invited: true } });
    if (p === "/models") return route.fulfill({ json: models });
    if (p === "/roadmaps") return route.fulfill({ json: { roadmaps: many } });
    if (p === `/roadmaps/${ID}`) return route.fulfill({ json: roadmap });
    if (p === `/roadmaps/${ID}/path`) return route.fulfill({ json: fullPath });
    if (p.startsWith(`/roadmaps/${ID}/progress/`)) {
      const done = (route.request().postDataJSON() as { done: boolean } | null)?.done ?? true;
      return route.fulfill({ json: { concept_id: p.split("/").at(-1), done, updated_at: "2026-12-20T10:00:00Z", progress: { done: done ? 1 : 0, total: roadmap.concepts.length, percent: done ? 3 : 0, done_concept_ids: done ? [p.split("/").at(-1)] : [] } } });
    }
    return route.abort();
  });
}

const heights = (page: Page) => page.evaluate(() => ({ page: document.documentElement.scrollHeight, content: Math.ceil(document.body.getBoundingClientRect().height), window: window.innerHeight }));

async function expectNoEmptyScroll(page: Page, where: string) {
  const h = await heights(page);
  expect(h.page, `${where}: page ${h.page}px, content ${h.content}px, window ${h.window}px`).toBeLessThanOrEqual(Math.max(h.content, h.window) + 1);
}

for (const [size, viewport] of Object.entries(SIZES)) {
  // Hidden checkbox inputs must stay inside the path's scroll container.
  test(`roadmap Path view (${size}): the page is no taller than the window and the last concept can be reached, ticked and focused`, async ({ page }) => {
    await mockApi(page);
    await page.setViewportSize(viewport);
    await page.goto(`/r/${ID}`);
    await page.getByRole("tab", { name: "Path" }).click();
    const heading = page.getByRole("heading", { name: last.concept_title });
    await expect(heading).toBeAttached({ timeout: 20000 });

    let h = await heights(page);
    expect(h.page, `page ${h.page}px in a ${h.window}px window`).toBeLessThanOrEqual(h.window);

    await expect(heading).not.toBeInViewport();
    await page.mouse.move(viewport.width / 2, viewport.height / 2);
    await expect(async () => { await page.mouse.wheel(0, 4000); await expect(heading).toBeInViewport({ timeout: 200 }); }).toPass({ timeout: 15000 });
    expect(await page.evaluate(() => window.scrollY)).toBe(0);

    const box = page.getByRole("checkbox", { name: `Mark ${last.concept_title} as done` });
    await box.focus();
    await page.keyboard.press("Space");
    await expect(box).toBeChecked();
    const target = box.locator("xpath=..");
    await expect(target).toBeInViewport();
    expect(await target.locator("span").first().evaluate((e) => getComputedStyle(e).outlineStyle)).not.toBe("none");
    await target.click();
    await expect(box).not.toBeChecked();
    const top = page.getByRole("checkbox").first();
    await top.focus();
    await expect(top.locator("xpath=..")).toBeInViewport();
    h = await heights(page);
    expect(h.page).toBeLessThanOrEqual(h.window);
    expect(await page.evaluate(() => window.scrollY)).toBe(0);
  });

  test(`roadmap Graph view and the other pages (${size}): none scrolls past its content`, async ({ page }) => {
    await mockApi(page);
    await page.setViewportSize(viewport);
    await page.goto(`/r/${ID}`);
    await page.getByRole("tab", { name: "Graph" }).click();
    await expect(page.locator(".react-flow__node-concept").first()).toBeAttached({ timeout: 20000 });
    await page.waitForTimeout(500);
    const h = await heights(page);
    expect(h.page, `Graph: page ${h.page}px in a ${h.window}px window`).toBeLessThanOrEqual(h.window);

    for (const [where, ready] of [["/roadmaps", "Roadmap 24"], ["/new", "New roadmap"], ["/settings", "Settings"], ["/", null]] as const) {
      await page.goto(where);
      await expect(ready ? page.getByText(ready).first() : page.locator("h1").first()).toBeAttached({ timeout: 20000 });
      for (let y = 0; y < 12; y++) await page.mouse.wheel(0, 900);
      await page.waitForTimeout(700);
      await expectNoEmptyScroll(page, where);
    }
  });
}

test("the scrollbars are drawn for a dark page", async ({ page }) => {
  await mockApi(page);
  await page.goto("/settings");
  expect(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme)).toBe("dark");
});
