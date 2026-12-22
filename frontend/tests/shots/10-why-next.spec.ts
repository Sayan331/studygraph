/**
 * 10-why-next.spec.ts - the "why this comes next" line of a path step is shown whole, on a phone and on a desktop. The API is mocked: nothing is
 * spent and the backend need not be running.
 * Why: the line can be up to 300 characters. It used to be clipped to two lines, which on a phone hid the end of most sentences.
 */
import { test, expect, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { signedIn } from "./auth";

const roadmap = JSON.parse(fs.readFileSync(path.join(__dirname, "../../lib/sample/roadmap.json"), "utf-8"));
const samplePath = JSON.parse(fs.readFileSync(path.join(__dirname, "../../lib/sample/path.json"), "utf-8"));
const ID = roadmap.id as string;
const LONG = "Now that you know how text is split into tokens and how each token becomes a vector that carries its meaning, this step shows how a transformer reads a whole sequence at once, lets every word look at every other word, and so builds the context each later step about retrieval and prompting needs.";
const longPath = { ...samplePath, steps: samplePath.steps.map((s: object) => ({ ...s, why_next: LONG })) };

async function mockApi(page: Page) {
  await signedIn(page);
  await page.route((url) => url.port === "8000", (route) => {
    const p = new URL(route.request().url()).pathname;
    if (p === "/me") return route.fulfill({ json: { email: "ada@example.com", email_verified: true, invited: true } });
    if (p === `/roadmaps/${ID}`) return route.fulfill({ json: roadmap });
    if (p === `/roadmaps/${ID}/path`) return route.fulfill({ json: longPath });
    return route.abort();
  });
}

for (const [size, viewport] of Object.entries({ phone: { width: 390, height: 844 }, desktop: { width: 1440, height: 900 } })) {
  test(`a 300-character line is shown whole (${size})`, async ({ page }) => {
    expect(LONG.length).toBeGreaterThan(280);
    expect(LONG.length).toBeLessThanOrEqual(300);
    await mockApi(page);
    await page.setViewportSize(viewport);
    await page.goto(`/r/${ID}`);
    await page.getByRole("tab", { name: "Path" }).click();
    const line = page.getByText(LONG).first();
    await expect(line).toBeVisible({ timeout: 20000 });

    const box = await line.evaluate((e) => ({
      hiddenBelow: e.scrollHeight - e.clientHeight,
      hiddenRight: e.scrollWidth - e.clientWidth,
      lines: Math.round(e.clientHeight / parseFloat(getComputedStyle(e).lineHeight)),
      right: e.getBoundingClientRect().right,
    }));
    expect(box.hiddenBelow, "text cut off at the bottom").toBeLessThanOrEqual(1);
    expect(box.hiddenRight, "text cut off at the side").toBeLessThanOrEqual(1);
    expect(box.right).toBeLessThanOrEqual(viewport.width);
    if (size === "phone") expect(box.lines, "a long line needs more than two lines on a phone").toBeGreaterThan(2);
    await line.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `test-output/screens/10-why-next-${size}.png` });
  });
}
