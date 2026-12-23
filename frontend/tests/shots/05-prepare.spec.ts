/**
 * 05-prepare.spec.ts - "Prepare this module" with the API mocked (no credits are spent): a roadmap whose modules 3-6 have no path steps yet.
 * Checks: waiting modules show the button; pressing it shows the credit estimate and starts nothing; Start posts the module id with the BYOK
 * headers; progress follows the stages; when the job ends the path is refetched and the module shows its steps.
 */
import { test, expect } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { signedIn } from "./auth";

const roadmap = JSON.parse(fs.readFileSync(path.join(__dirname, "../../lib/sample/roadmap.json"), "utf-8"));
const fullPath = JSON.parse(fs.readFileSync(path.join(__dirname, "../../lib/sample/path.json"), "utf-8"));
const ID = roadmap.id as string;
const SHOTS = "../test-output/screens";
const FAKE = { state: { provider: "gemini", keys: { gemini: "AIza-FAKE" }, choices: {} }, version: 0 };
const modulesSorted = [...roadmap.modules].sort((a: { position: number }, b: { position: number }) => a.position - b.position);
const firstTwo = new Set(modulesSorted.slice(0, 2).map((m: { id: string }) => m.id));
const thirdModule = modulesSorted[2] as { id: string; title: string };

const job = (status: string, stage: string | null) => ({ id: "p1", roadmap_id: ID, kind: "run_roadmap", status, stage, counts: {}, error: null, error_kind: null, created_at: "2026-12-20T10:00:00Z", updated_at: "2026-12-20T10:00:05Z" });

test.beforeEach(async ({ page }) => { await signedIn(page); });          // these screens need a signed-in learner (see auth.ts)

test("prepare a waiting module: estimate, start, progress, result", async ({ page }) => {
  await page.addInitScript((v) => localStorage.setItem("studygraph.settings.v1", JSON.stringify(v)), FAKE);
  let prepared = false;
  const stages = [job("running", "module 1/1: resolving"), job("running", "module 1/1: filling gaps"), job("running", "module 1/1: building path")];
  let posted: { body: unknown; key: string | undefined } | null = null;
  let started = 0;

  await page.route(`**/roadmaps/${ID}`, (r) => r.fulfill({ json: roadmap }));
  await page.route(`**/roadmaps/${ID}/path`, (r) => r.fulfill({ json: { ...fullPath, steps: fullPath.steps.filter((s: { module_id: string }) => prepared || firstTwo.has(s.module_id)) } }));
  await page.route(`**/roadmaps/${ID}/prepare_estimate*`, (r) => r.fulfill({ json: { steps: 4, already_prepared: false, max_credits: 8, roadmap_credits_left: 9, roadmap_credit_cap: 12, cycle_credits_left: 78 } }));
  await page.route(`**/roadmaps/${ID}/prepare`, async (r) => { started++; posted = { body: r.request().postDataJSON(), key: r.request().headers()["x-llm-key"] }; await r.fulfill({ status: 202, json: { roadmap_id: ID, job_id: "p1" } }); });
  await page.route("**/jobs/p1", (r) => { const j = stages.length > 1 ? stages.shift() : stages[0]; if (j!.status === "done") prepared = true; return r.fulfill({ json: j }); });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/r/${ID}`);
  await expect(page.getByRole("group", { name: `Prepare module: ${thirdModule.title}` })).toBeVisible({ timeout: 20000 });
  await page.screenshot({ path: `${SHOTS}/05-prepare-waiting-phone.png`, fullPage: false });

  const card = page.getByRole("group", { name: `Prepare module: ${thirdModule.title}` });
  await card.scrollIntoViewIfNeeded();
  await card.getByRole("button", { name: "Prepare this module" }).click();
  await expect(card.getByText("up to 8 transcript credits")).toBeVisible();
  await expect(card.getByText("9 of 12 credits left")).toBeVisible();
  expect(started).toBe(0);                                                       // looking at the cost starts nothing
  await card.screenshot({ path: `${SHOTS}/05-prepare-estimate-phone.png` });

  await card.getByRole("button", { name: "Start" }).click();
  await expect(card.getByText("Filling gaps with articles or notes")).toBeVisible({ timeout: 15000 });
  expect(posted!.body).toEqual({ module_id: thirdModule.id });
  expect(posted!.key).toBe("AIza-FAKE");
  await card.screenshot({ path: `${SHOTS}/05-prepare-progress-phone.png` });

  stages.splice(0, stages.length, job("done", "done"));
  await expect(page.getByRole("heading", { name: "Document Ingestion and Parsing" })).toBeVisible({ timeout: 20000 });   // the module's steps appear
  await expect(page.getByRole("group", { name: `Prepare module: ${thirdModule.title}` })).toBeHidden();
  await page.screenshot({ path: `${SHOTS}/05-prepare-done-phone.png` });
});

test("a failed prepare offers Prepare again (also after a reload), never Retry", async ({ page }) => {
  await page.addInitScript((v) => localStorage.setItem("studygraph.settings.v1", JSON.stringify(v)), FAKE);
  const started: unknown[] = [];
  let retried = 0;
  await page.route(`**/roadmaps/${ID}`, (r) => r.fulfill({ json: roadmap }));
  await page.route(`**/roadmaps/${ID}/path`, (r) => r.fulfill({ json: { ...fullPath, steps: fullPath.steps.filter((s: { module_id: string }) => firstTwo.has(s.module_id)) } }));
  await page.route(`**/roadmaps/${ID}/prepare_estimate*`, (r) => r.fulfill({ json: { steps: 4, already_prepared: false, max_credits: 8, roadmap_credits_left: 9, roadmap_credit_cap: 12, cycle_credits_left: 78 } }));
  await page.route(`**/roadmaps/${ID}/prepare`, async (r) => { started.push(r.request().postDataJSON()); await r.fulfill({ status: 202, json: { roadmap_id: ID, job_id: `f${started.length}` } }); });
  await page.route("**/jobs/*/retry", (r) => { retried++; return r.fulfill({ status: 409, json: { detail: "no" } }); });
  await page.route("**/jobs/f1", (r) => r.fulfill({ json: { ...job("failed", "module 1/1: resolving"), id: "f1", error: "The model is overloaded.", error_kind: "unavailable" } }));
  await page.route("**/jobs/f2", (r) => r.fulfill({ json: { ...job("running", "module 1/1: filling gaps"), id: "f2" } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/r/${ID}`);
  const card = page.getByRole("group", { name: `Prepare module: ${thirdModule.title}` });
  await card.getByRole("button", { name: "Prepare this module" }).click({ timeout: 20000 });
  await card.getByRole("button", { name: "Start" }).click();
  await expect(card.getByText("The job stopped.")).toBeVisible({ timeout: 15000 });
  await expect(card.getByRole("button", { name: "Prepare again" })).toBeVisible();
  await expect(card.getByRole("button", { name: "Retry" })).toHaveCount(0);

  await page.route(`**/roadmaps/${ID}`, (r) => r.fulfill({ json: { ...roadmap, latest_job: { id: "f1", kind: "run_roadmap", status: "failed", stage: null, module_id: thirdModule.id, concept_id: null, updated_at: "2026-12-20T10:00:05Z" } } }));
  await page.reload();                                        // the server remembers the failed job
  await expect(card.getByText("The job stopped.")).toBeVisible({ timeout: 20000 });
  await expect(card.getByRole("button", { name: "Retry" })).toHaveCount(0);
  await card.screenshot({ path: `${SHOTS}/05-prepare-failed-phone.png` });
  await card.getByRole("button", { name: "Prepare again" }).click();
  await expect(card.getByText("Filling gaps with articles or notes")).toBeVisible({ timeout: 15000 });
  expect(started).toEqual([{ module_id: thirdModule.id }, { module_id: thirdModule.id }]);    // a normal prepare of the same module
  expect(retried).toBe(0);
});

test("graph shows the banner for waiting modules and hollow 'not prepared' nodes", async ({ page }) => {
  await page.route(`**/roadmaps/${ID}`, (r) => r.fulfill({ json: roadmap }));
  await page.route(`**/roadmaps/${ID}/path`, (r) => r.fulfill({ json: { ...fullPath, steps: fullPath.steps.filter((s: { module_id: string }) => firstTwo.has(s.module_id)) } }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/r/${ID}`);
  await expect(page.getByText("4 modules are not prepared yet")).toBeVisible({ timeout: 20000 });
  await page.getByRole("button", { name: "Fit whole graph on screen" }).click();
  await page.waitForTimeout(700);
  await page.screenshot({ path: `${SHOTS}/05-graph-waiting-modules-desktop.png` });
  await expect(page.getByRole("button", { name: /not prepared yet$/ }).first()).toBeVisible();   // status in words, not only colour
});

test("graph: Prepare buttons on lane titles and in an unprepared concept's panel (estimate first, then start)", async ({ page }) => {
  await page.addInitScript((v) => localStorage.setItem("studygraph.settings.v1", JSON.stringify(v)), FAKE);
  let started = 0;
  await page.route(`**/roadmaps/${ID}`, (r) => r.fulfill({ json: roadmap }));
  await page.route(`**/roadmaps/${ID}/path`, (r) => r.fulfill({ json: { ...fullPath, steps: fullPath.steps.filter((s: { module_id: string }) => firstTwo.has(s.module_id)) } }));
  await page.route(`**/roadmaps/${ID}/prepare_estimate*`, (r) => r.fulfill({ json: { steps: 4, already_prepared: false, max_credits: 8, roadmap_credits_left: 9, roadmap_credit_cap: 12, cycle_credits_left: 78 } }));
  await page.route(`**/roadmaps/${ID}/prepare`, async (r) => { started++; await r.fulfill({ status: 202, json: { roadmap_id: ID, job_id: "p2" } }); });
  await page.route("**/jobs/p2", (r) => r.fulfill({ json: job("running", "module 1/1: resolving") }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/r/${ID}`);

  // the first modules are prepared: no button on their titles; the zoom controls do not cover the first lane title
  await expect(page.getByRole("button", { name: "Zoom in" })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole("button", { name: /^Prepare this module: Python/ })).toHaveCount(0);
  const title = await page.getByText("Python Fundamentals for RAG").first().boundingBox();
  const controls = await page.getByRole("button", { name: "Zoom in" }).boundingBox();
  expect(title!.x + title!.width).toBeLessThan(controls!.x);                       // title ends left of the controls (or they are on another row)

  await page.getByRole("button", { name: "Fit whole graph on screen" }).click();
  await page.waitForTimeout(600);
  await page.getByRole("button", { name: `Prepare this module: ${thirdModule.title}` }).click();
  const panel = page.getByRole("complementary", { name: `Module: ${thirdModule.title}` });
  await expect(panel.getByText("Not prepared yet.")).toBeVisible();
  await panel.getByRole("button", { name: "Prepare this module" }).click();
  await expect(panel.getByText("up to 8 transcript credits")).toBeVisible();
  expect(started).toBe(0);
  await page.screenshot({ path: `${SHOTS}/06-graph-prepare-lane-desktop.png` });
  await panel.getByRole("button", { name: "Start" }).click();
  await expect(panel.getByText("Finding the best video segments")).toBeVisible({ timeout: 15000 });
  expect(started).toBe(1);
});

test("graph: an unprepared concept's panel offers the same prepare card", async ({ page }) => {
  await page.route(`**/roadmaps/${ID}`, (r) => r.fulfill({ json: roadmap }));
  await page.route(`**/roadmaps/${ID}/path`, (r) => r.fulfill({ json: { ...fullPath, steps: fullPath.steps.filter((s: { module_id: string }) => firstTwo.has(s.module_id)) } }));
  await page.route(`**/roadmaps/${ID}/prepare_estimate*`, (r) => r.fulfill({ json: { steps: 4, already_prepared: false, max_credits: 8, roadmap_credits_left: 9, roadmap_credit_cap: 12, cycle_credits_left: 78 } }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/r/${ID}`);
  const concept = roadmap.concepts.find((c: { module_id: string }) => c.module_id === thirdModule.id) as { title: string };
  await expect(page.getByRole("button", { name: "Zoom in" })).toBeVisible({ timeout: 20000 });
  await page.getByRole("button", { name: "Fit whole graph on screen" }).click();
  const node = page.getByRole("button", { name: new RegExp(`^${concept.title}`) }).first();
  await node.focus();
  await page.keyboard.press("Enter");                                       // the keyboard path every node supports
  const panel = page.getByRole("complementary", { name: `Details: ${concept.title}` });
  await expect(panel.getByRole("button", { name: "Prepare this module" })).toBeVisible();
  await panel.getByRole("button", { name: "Prepare this module" }).click();
  await expect(panel.getByText("up to 8 transcript credits")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/06-graph-prepare-concept-desktop.png` });
});
