import { test, expect } from "@playwright/test";

test("landing page reaches the backend", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("status").filter({ hasText: /Server/ })).toContainText("Server online", { timeout: 15000 });
});
