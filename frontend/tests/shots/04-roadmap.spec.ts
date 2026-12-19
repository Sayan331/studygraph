/**
 * 04-roadmap.spec.ts - the real graph and Path view on the stored sample roadmap (real API data, read-only, no LLM calls).
 * Screenshots: desktop opening view, desktop with a selected concept, phone default (Path), phone graph centred on the selected node.
 * Checks: desktop opens on the Graph tab and phone on Path; minimap/zoom/fit exist; chain highlight dims others to 40%; nodes are keyboard
 * focusable buttons; full title on hover; statuses are exposed in text, not only colour.
 */
import { test, expect } from "@playwright/test";
import { resetProgress } from "./helpers";
import { signedIn } from "./auth";

const ID = "b03300fa-df93-4e8b-ae31-86a673012a23";
const SHOTS = "../test-output/screens";

test.beforeEach(async ({ page }) => { await signedIn(page); });          // these screens need a signed-in learner (see auth.ts)

test("desktop graph", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/r/${ID}`);
  await expect(page.getByRole("tab", { name: "Graph" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("button", { name: /^Tokens and Subword Tokenization/ })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole("button", { name: "Fit whole graph on screen" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Zoom in" })).toBeVisible();
  await expect(page.getByLabel("Minimap")).toBeVisible();
  await page.waitForTimeout(600);
  await page.screenshot({ path: `${SHOTS}/04-graph-open-desktop.png` });

  const decoding = page.getByRole("button", { name: /^LLM Decoding Strategies/ });
  await expect(decoding).toHaveAttribute("title", /LLM Decoding Strategies, foundation, about 30 minutes, has video/);   // full title on hover + status in words
  await decoding.focus();
  await page.keyboard.press("Enter");                                                                                    // keyboard selects
  await expect(page.getByRole("complementary", { name: /Details: LLM Decoding Strategies/ })).toBeVisible();
  await page.waitForTimeout(700);
  await page.screenshot({ path: `${SHOTS}/04-graph-selected-desktop.png` });

  const dimmed = await page.locator(".react-flow__node-concept").evaluateAll((els) => els.filter((e) => getComputedStyle(e.firstElementChild!).opacity === "0.4").length);
  expect(dimmed).toBe(31 - 13);                                                                                           // all outside the 13-concept chain

  await page.getByRole("button", { name: "Fit whole graph on screen" }).click();
  await page.waitForTimeout(600);
  await page.screenshot({ path: `${SHOTS}/04-graph-fit-desktop.png` });
  await page.getByRole("tab", { name: "Path" }).click();
  await expect(page.getByRole("heading", { name: "Tokens and Subword Tokenization" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/04-path-desktop.png` });
});

test("phone: Path is the default, graph centres on the selected node", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/r/${ID}`);
  await expect(page.getByRole("tab", { name: "Path" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("heading", { name: "Tokens and Subword Tokenization" })).toBeVisible({ timeout: 20000 });
  await page.screenshot({ path: `${SHOTS}/04-path-phone.png` });

  await page.getByRole("button", { name: "Show LLM Decoding Strategies in the graph" }).click();
  await expect(page.getByRole("tab", { name: "Graph" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("complementary", { name: /Details: LLM Decoding Strategies/ })).toBeVisible();
  await page.waitForTimeout(900);
  await page.screenshot({ path: `${SHOTS}/04-graph-selected-phone.png` });
  const box = await page.getByRole("button", { name: /^LLM Decoding Strategies/ }).boundingBox();
  expect(box).not.toBeNull();
  const cx = box!.x + box!.width / 2;
  expect(Math.abs(cx - 195)).toBeLessThan(40);                                                                            // horizontally centred on the node

  await page.getByRole("button", { name: "Show more" }).click();
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SHOTS}/04-panel-expanded-phone.png` });
});

test("path checkboxes: custom box, purple when checked, 44px tap target on a phone, visible keyboard focus", async ({ page, request }) => {
  await resetProgress(request);                                                     // ticks are saved on the real server now: start clean, end clean
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/r/${ID}`);
  const box = page.getByRole("checkbox", { name: "Mark Tokens and Subword Tokenization as done" });
  await expect(box).toBeAttached({ timeout: 20000 });
  const target = box.locator("xpath=..");
  const size = await target.boundingBox();
  expect(size!.width).toBeGreaterThanOrEqual(44);
  expect(size!.height).toBeGreaterThanOrEqual(44);
  await target.click();
  await expect(box).toBeChecked();
  const drawn = target.locator("span").first();
  await expect.poll(() => drawn.evaluate((e) => getComputedStyle(e).backgroundColor)).toBe("rgb(107, 76, 235)");   // #6B4CEB (after the colour transition)
  await box.focus();
  await page.keyboard.press("Space");
  await expect(box).not.toBeChecked();
  expect(await drawn.evaluate((e) => getComputedStyle(e).outlineStyle)).not.toBe("none");               // focus ring shows (keyboard)
  await target.click();
  await page.screenshot({ path: "../test-output/screens/04-path-checked-phone.png" });
  await resetProgress(request);
});
