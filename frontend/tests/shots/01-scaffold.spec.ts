/** 01-scaffold.spec.ts - the landing page's footer reaches the real API (CORS proof; needs the backend running on :8000). */
import { test, expect } from "@playwright/test";

test("landing page reaches the backend", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("status").filter({ hasText: /Server/ })).toContainText("Server online", { timeout: 15000 });
});
