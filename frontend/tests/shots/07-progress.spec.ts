/**
 * 07-progress.spec.ts - progress saved on the server and the "My roadmaps" page (real API, the stored sample roadmap; no LLM calls, no quota).
 * Checks: ticks are saved (survive a reload and show in the API), the graph shows a done marker, a failed save puts the box back with a clear
 * message, quick taps stay in order, the roadmap list shows status/modules/progress, the empty state points at "Build your roadmap" and the sample.
 * Every test resets the sample roadmap's progress before and after. Screenshots go to test-output/screens/.
 */
import { test, expect, type Page } from "@playwright/test";
import { signedIn } from "./auth";
import { getSample, resetProgress, SAMPLE_ID, setDone } from "./helpers";

const SHOTS = "../test-output/screens";
const box = (page: Page, title: string) => page.getByRole("checkbox", { name: `Mark ${title} as done` });
const alert = (page: Page, text: string) => page.getByRole("alert").filter({ hasText: text });          // Next.js adds its own empty role=alert (route announcer)
const listCall = (url: URL) => url.port === "8000" && url.pathname === "/roadmaps";                 // the API call, not the page at /roadmaps
const saved = (page: Page) => page.waitForResponse((r) => r.url().includes("/progress/") && r.request().method() === "PUT");

test.beforeEach(async ({ page, request }) => { await signedIn(page); await resetProgress(request); });
test.afterEach(async ({ request }) => { await resetProgress(request); });

async function openPath(page: Page, width: number, height: number) {
  await page.setViewportSize({ width, height });
  await page.goto(`/r/${SAMPLE_ID}`);
  if (width >= 640) await page.getByRole("tab", { name: "Path" }).click();
  await expect(box(page, "Python Syntax and Data Structures")).toBeAttached({ timeout: 20000 });
}

test("ticks are saved on the server: they survive a reload, the totals update, and the graph shows done markers", async ({ page, request }) => {
  await openPath(page, 1440, 900);
  const titles = ["Python Syntax and Data Structures", "Text Embeddings and Dense Representations", "Transformer Architecture Fundamentals"];
  for (const t of titles) {
    const response = saved(page);
    await box(page, t).locator("xpath=..").click();
    expect((await response).status()).toBe(200);
  }
  await expect(page.getByTestId("progress-line")).toHaveText("3 of 26 concepts done · 11%");
  await expect(page.getByRole("progressbar", { name: "Roadmap progress" })).toHaveAttribute("aria-valuenow", "11");
  expect((await getSample(request)).progress.done).toBe(3);                            // really on the server

  await page.reload();
  await page.getByRole("tab", { name: "Path" }).click();
  await expect(box(page, "Text Embeddings and Dense Representations")).toBeChecked({ timeout: 20000 });
  await expect(page.getByTestId("progress-line")).toHaveText("3 of 26 concepts done · 11%");
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${SHOTS}/07-path-progress-desktop.png` });

  await page.getByRole("tab", { name: "Graph" }).click();
  await expect(page.locator("[data-done-badge]")).toHaveCount(3, { timeout: 20000 });
  await expect(page.getByRole("button", { name: /^Text Embeddings and Dense Representations.*marked done/ })).toBeVisible();
  await expect(page.getByLabel("Legend").getByText("Done")).toBeVisible();
  await page.waitForTimeout(900);
  await page.screenshot({ path: `${SHOTS}/07-graph-done-desktop.png` });                      // the graph as it opens, three concepts marked
  await page.getByRole("button", { name: /^Text Embeddings and Dense Representations/ }).focus();                 // keyboard, like 04-roadmap: a mouse click on a canvas node can miss
  await page.keyboard.press("Enter");
  await expect(page.getByRole("complementary", { name: /Details: Text Embeddings and Dense Representations/ }).getByText("· Done")).toBeVisible();
  await page.waitForTimeout(700);
  await page.screenshot({ path: `${SHOTS}/07-graph-done-selected-desktop.png` });
});

test("phone: a path with some steps done", async ({ page }) => {
  await openPath(page, 390, 844);
  for (const t of ["Python Syntax and Data Structures", "Text Embeddings and Dense Representations"]) {
    const response = saved(page);
    await box(page, t).locator("xpath=..").click();
    await response;
  }
  await expect(page.getByTestId("progress-line")).toHaveText("2 of 26 concepts done · 7%");
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.locator("div.overflow-y-auto").first().evaluate((e) => e.scrollTo(0, 0));
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${SHOTS}/07-path-progress-phone.png` });
});

test("a failed save puts the box back and says so (server error, then no connection)", async ({ page, request }) => {
  await openPath(page, 390, 844);
  const tokens = box(page, "Python Syntax and Data Structures");
  await page.route("**/progress/**", (route) => route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ detail: "Database is busy." }) }));
  await tokens.locator("xpath=..").click();
  await expect(alert(page, "Could not save your progress")).toContainText("(Database is busy.)");
  await expect(tokens).not.toBeChecked();                                               // the box is back as it was
  await expect(page.getByTestId("progress-line")).toHaveText("0 of 26 concepts done");
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SHOTS}/07-path-save-error-phone.png` });
  await alert(page, "Could not save").getByRole("button", { name: "Dismiss this message" }).click();   // a stopped job has its own message
  await expect(alert(page, "Could not save")).toHaveCount(0);

  await page.unroute("**/progress/**");
  await page.route("**/progress/**", (route) => route.abort("connectionrefused"));
  await tokens.locator("xpath=..").click();
  await expect(alert(page, "Could not save your progress")).toContainText("Check that the server is running");
  await expect(tokens).not.toBeChecked();
  expect((await getSample(request)).progress.done).toBe(0);                             // nothing was saved

  await page.unroute("**/progress/**");                                                  // and once the server is back, the same tap works
  const response = saved(page);
  await tokens.locator("xpath=..").click();
  await response;
  await expect(tokens).toBeChecked();
  await expect(alert(page, "Could not save")).toHaveCount(0);
});

test("two quick taps on one box reach the server in order and end unticked", async ({ page, request }) => {
  await openPath(page, 1440, 900);
  const bodies: boolean[] = [];
  page.on("request", (r) => { if (r.method() === "PUT" && r.url().includes("/progress/")) bodies.push(r.postDataJSON().done); });
  const target = box(page, "Python Syntax and Data Structures").locator("xpath=..");
  await target.click();
  await target.click();
  await expect(box(page, "Python Syntax and Data Structures")).not.toBeChecked();
  await expect.poll(() => bodies).toEqual([true, false]);
  await expect.poll(async () => (await getSample(request)).progress.done).toBe(0);
});

test("My roadmaps: the stored roadmap with status, prepared modules and progress; the nav links to it", async ({ page, request }) => {
  const sample = await getSample(request);
  for (const slug of sample.study_order.slice(0, 4)) await setDone(request, sample.concepts.find((c) => c.slug === slug)!.id, true);
  // The public sample is never listed under "My roadmaps" (the real list SQL is proven by scripts.smoke_ownership_db), so this test shows the
  // sample's real shape as if it were the learner's own roadmap: the page's job here is to render what the list call returns.
  const done = 4;                                            // the four concepts ticked just above
  await page.route(listCall, (route) => route.fulfill({ json: { roadmaps: [{ id: SAMPLE_ID, title: "retrieval-augmented generation (RAG)", topics: ["RAG"], status: "ready", created_at: "2026-12-19T10:00:00Z",
    modules: 6, prepared_modules: 6, concepts: sample.concepts.length, done, percent: Math.floor((done * 100) / sample.concepts.length) }] } }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/new");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "My roadmaps" }).click();
  await expect(page).toHaveURL(/\/roadmaps$/);
  await expect(page.getByRole("heading", { level: 1, name: "My roadmaps" })).toBeVisible();
  const card = page.getByRole("listitem").filter({ has: page.getByRole("link", { name: /retrieval-augmented generation/i }) });
  await expect(card).toBeVisible({ timeout: 15000 });
  await expect(card.getByText("Ready")).toBeVisible();
  await expect(card.getByText("6 of 6 modules prepared")).toBeVisible();
  await expect(card.getByText("4 of 26 concepts done · 15%")).toBeVisible();
  await expect(card.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "15");
  await expect(card.getByText(/Created \d{1,2} \w{3} 2026/)).toBeVisible();
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SHOTS}/07-my-roadmaps-desktop.png` });
  await card.getByRole("link").click();                                                  // the whole card opens the roadmap
  await expect(page).toHaveURL(new RegExp(`/r/${SAMPLE_ID}$`));

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/roadmaps");
  await expect(page.getByText("4 of 26 concepts done · 15%")).toBeVisible({ timeout: 15000 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SHOTS}/07-my-roadmaps-phone.png` });
});

test("My roadmaps with no roadmaps: an empty state pointing at Build your roadmap and the sample; a failed load says so", async ({ page }) => {
  await page.route(listCall, (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ roadmaps: [] }) }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/roadmaps");
  const empty = page.getByTestId("empty-roadmaps");
  await expect(empty.getByRole("heading", { name: "No roadmaps yet" })).toBeVisible({ timeout: 15000 });
  await expect(empty.getByRole("link", { name: "Build your roadmap" })).toHaveAttribute("href", "/new");
  await expect(empty.getByRole("link", { name: "See the sample roadmaps" })).toHaveAttribute("href", "/samples");
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SHOTS}/07-my-roadmaps-empty-desktop.png` });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(empty).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: `${SHOTS}/07-my-roadmaps-empty-phone.png` });

  await page.unroute(listCall);
  await page.route(listCall, (route) => route.abort("connectionrefused"));
  await page.goto("/roadmaps");
  await expect(alert(page, "Cannot reach")).toBeVisible({ timeout: 15000 });
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
});
