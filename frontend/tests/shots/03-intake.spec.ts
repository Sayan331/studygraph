/**
 * 03-intake.spec.ts - the two-step intake and the progress screen, with every API call mocked (no LLM quota is spent).
 * Proves: validation messages, the follow-up question step, the answers reaching POST /roadmaps, progress stepper, failure + retry, done.
 */
import { test, expect, type Page } from "@playwright/test";
import { signedIn } from "./auth";

const SHOTS = "../test-output/screens";
const FAKE = { state: { provider: "gemini", keys: { gemini: "AIza-FAKE" }, choices: {} }, version: 0 };

async function withKey(page: Page) {
  await page.addInitScript((v) => localStorage.setItem("studygraph.settings.v1", JSON.stringify(v)), FAKE);
}

const job = (status: string, stage: string | null, extra: object = {}) => ({
  id: "j1", roadmap_id: "r1", kind: "generate", status, stage, counts: {}, error: null, error_kind: null,
  created_at: "2026-12-20T10:00:00Z", updated_at: "2026-12-20T10:00:05Z", ...extra,
});

test.beforeEach(async ({ page }) => { await signedIn(page); });          // these screens need a signed-in learner (see auth.ts)

test("intake: validation, questions, answers, progress, failure and retry, done", async ({ page }) => {
  await withKey(page);
  let created: { answers?: unknown; topics?: unknown } = {};
  const jobs: object[] = [job("running", "profiler"), job("running", "architect"), job("failed", "architect", { error: "[quota_exhausted] Gemini daily limit reached; resets in about 6 h.", error_kind: "quota_exhausted" })];
  await page.route("**/roadmaps/profile", (r) => r.fulfill({ json: { questions: ["Do you already know Python?", "How many hours can you study each week?"] } }));
  await page.route("**/roadmaps", async (r) => {
    created = r.request().postDataJSON();
    await r.fulfill({ status: 202, json: { roadmap_id: "r1", job_id: "j1" } });
  });
  await page.route("**/jobs/j1", (r) => r.fulfill({ json: jobs.length > 1 ? jobs.shift() : jobs[0] }));
  await page.route("**/jobs/j1/retry", (r) => { jobs.splice(0, jobs.length, job("running", "market_analyst", { id: "j2" })); return r.fulfill({ status: 202, json: { roadmap_id: "r1", job_id: "j2" } }); });
  await page.route("**/jobs/j2", (r) => r.fulfill({ json: jobs.length > 1 ? jobs.shift() : jobs[0] }));

  await page.goto("/new");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByText("Enter at least one topic")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/03-intake-errors-desktop.png`, fullPage: true });

  await page.getByLabel("What do you want to learn?").fill("RAG, vector databases");
  await expect(page.getByText("Enter at least one topic")).toBeHidden();      // the message goes away as soon as the field is fixed
  await page.getByLabel("Target role (optional)").fill("ML engineer");
  await page.getByLabel("Your background (optional)").fill("Final-year CS student, some Python.");
  await page.screenshot({ path: `${SHOTS}/03-intake-form-desktop.png`, fullPage: true });
  await page.getByRole("button", { name: "Continue" }).click();

  await expect(page.getByRole("heading", { name: "A few quick questions" })).toBeVisible();
  await page.getByLabel("Do you already know Python?").fill("Yes, two years");
  await page.screenshot({ path: `${SHOTS}/03-intake-questions-desktop.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${SHOTS}/03-intake-questions-phone.png`, fullPage: true });
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.getByRole("button", { name: "Build my roadmap" }).click();

  await expect(page.getByRole("heading", { name: "Building your roadmap" })).toBeVisible();
  expect(created.topics).toEqual(["RAG", "vector databases"]);
  expect(created.answers).toEqual([{ question: "Do you already know Python?", answer: "Yes, two years" }]);   // the unanswered one is dropped
  await expect(page.getByText("Designing the concept graph")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/03-progress-running-desktop.png` });

  await expect(page.getByText("The job stopped.")).toBeVisible({ timeout: 15000 });
  await page.screenshot({ path: `${SHOTS}/03-progress-failed-desktop.png` });
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page).toHaveURL(/job=j2/);
  jobs.splice(0, jobs.length, job("done", "done", { id: "j2" }));
  await expect(page.getByRole("link", { name: "Open your roadmap" })).toBeVisible({ timeout: 15000 });
  await page.screenshot({ path: `${SHOTS}/03-progress-done-desktop.png` });
});

test("intake without a key shows the Settings hint and blocks Continue", async ({ page }) => {
  await page.goto("/new");
  await expect(page.getByText("You have not set an API key yet.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Continue" })).toBeDisabled();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${SHOTS}/03-intake-nokey-phone.png`, fullPage: true });
});
