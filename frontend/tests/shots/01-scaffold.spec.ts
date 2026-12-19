/** 01-scaffold.spec.ts - screenshot of the scaffold: the landing page reaching the API (CORS proof). */
import { test, expect } from "@playwright/test";

test("landing page reaches the backend", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("status")).toContainText("ok", { timeout: 15000 });
  await page.screenshot({ path: "../test-output/screens/01-scaffold-desktop.png" });
});
