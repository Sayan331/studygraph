/**
 * 11-jobs.spec.ts - a job survives closing the tab (API mocked; nothing is started for real and nothing is spent).
 * The tab is closed while a job runs, or after it stopped; a new tab opens at the front page and must find the progress, or the right next step:
 * "Retry" only for planning, "Prepare again" for a module. A signed-out visitor sees nothing.
 */
import { test, expect, type BrowserContext, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { signedIn } from "./auth";

const roadmap = JSON.parse(fs.readFileSync(path.join(__dirname, "../../lib/sample/roadmap.json"), "utf-8"));
const fullPath = JSON.parse(fs.readFileSync(path.join(__dirname, "../../lib/sample/path.json"), "utf-8"));
const ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee";
const SHOTS = "../test-output/screens";
const FAKE = { state: { provider: "gemini", keys: { gemini: "AIza-FAKE" }, choices: {} }, version: 0 };
const modules = [...roadmap.modules].sort((a: { position: number }, b: { position: number }) => a.position - b.position);
const prepared = new Set(modules.slice(0, 2).map((m: { id: string }) => m.id));
const third = modules[2] as { id: string; title: string };

type Job = { id: string; kind: string; status: string; stage: string | null; module_id: string | null };
type Server = { job: Job; planned: boolean; posts: string[] };

const now = () => new Date().toISOString();
const latest = (j: Job) => ({ id: j.id, kind: j.kind, status: j.status, stage: j.stage, module_id: j.module_id, concept_id: null, updated_at: now() });
const jobRow = (j: Job) => ({ ...latest(j), roadmap_id: ID, counts: {}, created_at: now(), error: j.status === "failed" ? "The model is overloaded." : null, error_kind: j.status === "failed" ? "unavailable" : null });

async function openTab(context: BrowserContext, server: Server): Promise<Page> {
  const page = await context.newPage();
  await signedIn(page);
  await page.addInitScript((v) => localStorage.setItem("studygraph.settings.v1", JSON.stringify(v)), FAKE);
  const view = () => ({ ...roadmap, id: ID, is_sample: false, latest_job: latest(server.job), ...(server.planned ? {} : { concepts: [], modules: [], edges: [], study_order: [], status: "planning" }) });
  await page.route((u) => u.port === "8000" && u.pathname === "/roadmaps", (r) => r.fulfill({ json: { roadmaps: [{ id: ID, title: "My test roadmap", topics: ["x"], status: "planning", created_at: now(), modules: 0, prepared_modules: 0, concepts: 0, done: 0, percent: 0, latest_job: latest(server.job) }] } }));
  await page.route(`**:8000/roadmaps/${ID}`, (r) => r.fulfill({ json: view() }));
  await page.route(`**:8000/roadmaps/${ID}/path`, (r) => r.fulfill({ json: { ...fullPath, roadmap_id: ID, steps: server.planned ? fullPath.steps.filter((s: { module_id: string }) => prepared.has(s.module_id)) : [] } }));
  await page.route("**:8000/jobs/*", (r) => r.fulfill({ json: jobRow(server.job) }));
  await page.route("**:8000/jobs/*/retry", (r) => { server.posts.push("retry"); server.job = { ...server.job, id: "j2", status: "running", stage: "architect" }; return r.fulfill({ status: 202, json: { roadmap_id: ID, job_id: "j2" } }); });
  await page.route(`**:8000/roadmaps/${ID}/prepare`, (r) => { server.posts.push(`prepare ${r.request().postDataJSON().module_id}`); server.job = { ...server.job, id: "j3", status: "running", stage: "module 1/1: resolving" }; return r.fulfill({ status: 202, json: { roadmap_id: ID, job_id: "j3" } }); });
  return page;
}

const banner = (page: Page) => page.getByRole("complementary", { name: "Your work in progress" });

test("planning: a new tab at the front page finds the progress", async ({ context }) => {
  const server: Server = { job: { id: "j1", kind: "generate", status: "running", stage: "market_analyst", module_id: null }, planned: false, posts: [] };
  const first = await openTab(context, server);
  await first.goto(`/r/${ID}`);
  await expect(first.getByText("Checking what interviewers ask")).toBeVisible({ timeout: 20000 });
  await first.close();                                                             // the learner closes the tab

  server.job.stage = "architect";
  const page = await openTab(context, server);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(banner(page).getByText("Planning, step 3 of 4")).toBeVisible({ timeout: 20000 });
  await page.screenshot({ path: `${SHOTS}/11-front-page-running-phone.png` });
  await banner(page).getByRole("link", { name: "Open it" }).click();
  await expect(page.getByText("Designing the concept graph")).toBeVisible({ timeout: 20000 });
  await expect(banner(page)).toHaveCount(0);                                       // the page itself shows the job
  server.job.status = "done"; server.planned = true;
  await expect(page.getByRole("tab", { name: "Path" })).toBeVisible({ timeout: 20000 });   // the finished roadmap appears by itself
});

test("planning that failed: a new tab offers Retry", async ({ context }) => {
  const server: Server = { job: { id: "j1", kind: "generate", status: "failed", stage: "architect", module_id: null }, planned: false, posts: [] };
  const page = await openTab(context, server);
  await page.goto("/");
  await expect(banner(page).getByText("Stopped: Retry")).toBeVisible({ timeout: 20000 });
  await banner(page).getByRole("link", { name: "Open it" }).click();
  await expect(page.getByRole("button", { name: "Retry" })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole("button", { name: "Prepare again" })).toHaveCount(0);
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByText("Designing the concept graph")).toBeVisible({ timeout: 20000 });
  expect(server.posts).toEqual(["retry"]);
});

test("preparing a module: the tab is closed, a new one finds the progress on the roadmap and in the module", async ({ context }) => {
  const server: Server = { job: { id: "j1", kind: "run_roadmap", status: "running", stage: "module 1/1: filling gaps", module_id: third.id }, planned: true, posts: [] };
  const page = await openTab(context, server);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/roadmaps");
  await expect(page.getByRole("list", { name: "Your roadmaps" }).getByText("Preparing a module, step 2 of 3")).toBeVisible({ timeout: 20000 });
  await banner(page).getByRole("link", { name: "Open it" }).click();
  await expect(page.getByText(`Preparing "${third.title}"`)).toBeVisible({ timeout: 20000 });
  const card = page.getByRole("group", { name: `Prepare module: ${third.title}` });
  await expect(card.getByText("Filling gaps with articles or notes")).toBeVisible();
  await expect(card.getByRole("button", { name: "Prepare this module" })).toHaveCount(0);
  await page.screenshot({ path: `${SHOTS}/11-module-running-phone.png` });
});

test("a preparation that failed: a new tab offers Prepare again, never Retry; a dismissed notice stays away", async ({ context }) => {
  const server: Server = { job: { id: "j1", kind: "run_roadmap", status: "failed", stage: "module 1/1: resolving", module_id: third.id }, planned: true, posts: [] };
  const page = await openTab(context, server);
  await page.goto("/");
  await expect(banner(page).getByText("Stopped: Prepare again")).toBeVisible({ timeout: 20000 });
  await banner(page).getByRole("link", { name: "Open it" }).click();
  await expect(page.getByText(`Preparing "${third.title}" stopped.`)).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
  await page.screenshot({ path: `${SHOTS}/11-module-failed-desktop.png` });
  await page.getByRole("button", { name: "Prepare again" }).first().click();
  await expect(page.getByText(`Preparing "${third.title}"`).first()).toBeVisible({ timeout: 20000 });
  expect(server.posts).toEqual([`prepare ${third.id}`]);

  server.job = { ...server.job, status: "failed" };
  await page.goto("/");
  await banner(page).getByRole("button", { name: "Dismiss this message" }).click({ timeout: 20000 });
  await page.reload();
  await page.waitForTimeout(1500);
  await expect(banner(page)).toHaveCount(0);
});

test("a signed-out visitor sees no notice", async ({ page }) => {
  let asked = 0;
  await page.route((u) => u.port === "8000" && u.pathname === "/roadmaps", (r) => { asked++; return r.fulfill({ status: 401, json: { detail: "Please sign in." } }); });
  await page.goto("/");
  await page.waitForTimeout(1500);
  await expect(banner(page)).toHaveCount(0);
  expect(asked).toBe(0);
});
