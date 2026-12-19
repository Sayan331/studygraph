/**
 * 02-settings.spec.ts - Settings screen: screenshots at desktop and phone width, and a click-through that proves
 * (1) the key is saved in localStorage only, (2) "Test key" sends it as headers (the reply is mocked: no LLM quota is spent),
 * (3) model and thinking choices turn into the X-LLM-* headers, (4) the key never appears in a URL.
 */
import { test, expect } from "@playwright/test";

const FAKE_KEY = "AIza-FAKE-KEY-FOR-SCREENSHOT";

test("settings: key, models, thinking, test key", async ({ page }) => {
  const seen: { url: string; headers: Record<string, string> }[] = [];
  await page.route("**/keys/test", async (route) => {
    seen.push({ url: route.request().url(), headers: route.request().headers() });
    await route.fulfill({ json: { ok: true, provider: "gemini", model: "gemini/gemini-flash-lite-latest", reply: "StudyGraph key OK", tokens_in: 12, tokens_out: 6, seconds: 1.3 } });
  });

  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Provider and key" })).toBeVisible();
  await page.getByLabel("API key").fill(FAKE_KEY);
  await page.getByLabel("Deep model", { exact: true }).selectOption({ label: "Gemini Flash (latest alias) · balanced" });
  await page.getByLabel("How hard the deep model reasons before answering").selectOption("medium");
  await page.getByRole("button", { name: "Test key" }).click();
  await expect(page.getByText("Key works")).toBeVisible();

  const request = seen[0]!;
  expect(request.headers["x-llm-key"]).toBe(FAKE_KEY);
  expect(request.headers["x-llm-provider"]).toBe("gemini");
  expect(request.headers["x-llm-model-strong"]).toBe("gemini/gemini-flash-latest");
  expect(request.headers["x-llm-thinking"]).toBe("medium");
  expect(request.headers["x-llm-model-cheap"]).toBeUndefined();            // left on default: not sent
  expect(request.url).not.toContain(FAKE_KEY);

  const stored = await page.evaluate(() => localStorage.getItem("studygraph.settings.v1"));
  expect(stored).toContain(FAKE_KEY);                                      // saved in this browser
  await page.screenshot({ path: "../test-output/screens/02-settings-desktop.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "../test-output/screens/02-settings-phone.png", fullPage: true });
  await page.reload();
  await expect(page.getByLabel("API key")).toHaveValue(FAKE_KEY);          // restored after a reload

  await page.getByRole("button", { name: "Remove key" }).click();
  expect(await page.evaluate(() => localStorage.getItem("studygraph.settings.v1"))).not.toContain(FAKE_KEY);
});

test("settings: OpenAI is offered, flagged not live-verified, and models show cost hints", async ({ page }) => {
  await page.goto("/settings");
  await page.getByLabel("Provider", { exact: true }).selectOption("openai");
  await expect(page.getByRole("note")).toContainText("Not live-verified");
  await expect(page.getByLabel("Deep model", { exact: true }).locator("option", { hasText: "GPT-5.6 Sol" })).toHaveText(/most expensive/);
  await expect(page.getByLabel("Fast model", { exact: true }).locator("option").first()).toContainText("cheapest");
  await page.screenshot({ path: "../test-output/screens/02-settings-openai-desktop.png", fullPage: true });
  await page.getByLabel("Provider", { exact: true }).selectOption("anthropic");
  await expect(page.getByRole("note")).toHaveCount(0);                     // the flag is only for OpenAI
  await expect(page.getByLabel("Deep model", { exact: true }).locator("option", { hasText: "Claude Opus 5.5" })).toHaveText(/most expensive/);
  await page.screenshot({ path: "../test-output/screens/02-settings-anthropic-desktop.png", fullPage: true });
});
