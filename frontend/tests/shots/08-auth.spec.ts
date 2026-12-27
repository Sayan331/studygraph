/**
 * 08-auth.spec.ts - sign-in, sign-out and what a signed-out visitor sees. Supabase is mocked (tests/shots/auth.ts); the roadmap API is the real
 * local one. Checks: protected pages send you to sign-in and back; the email link and GitHub round trips; error screens; open-redirect attempts;
 * the account menu and sign-out (the LLM key is removed by default and kept on request); the bearer token is sent to the API; a 401 signs this device
 * out; the public sample is readable signed out and each of its progress boxes leads to sign-in. Screenshots go to test-output/screens/.
 */
import { test, expect, type Page } from "@playwright/test";
import { ADA, mockSupabase, SESSION_KEY, signedIn, TOKEN } from "./auth";
import { SAMPLE_ID } from "./helpers";

const SHOTS = "../test-output/screens";
const alert = (page: Page, text: string) => page.getByRole("alert").filter({ hasText: text });          // Next.js adds its own empty role=alert (route announcer)
const settingsKey = () => localStorage.getItem("studygraph.settings.v1");
const session = (page: Page) => page.evaluate((k) => localStorage.getItem(k), SESSION_KEY);

async function saveKey(page: Page) {
  await page.evaluate(() => localStorage.setItem("studygraph.settings.v1", JSON.stringify({ state: { provider: "gemini", keys: { gemini: "AIza-test-key" }, choices: {} }, version: 0 })));
}

test.describe("signed out", () => {
  test("protected pages send you to sign-in, then bring you back", async ({ page }) => {
    await mockSupabase(page);
    for (const [path, next] of [["/new", "%2Fnew"], ["/roadmaps", "%2Froadmaps"]] as const) {
      await page.goto(path);
      await expect(page).toHaveURL(new RegExp(`/sign-in\\?next=${next}$`), { timeout: 15000 });
    }
    await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  });

  test("sign-in screen: GitHub and email, desktop and phone", async ({ page }) => {
    await mockSupabase(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/sign-in?next=%2Fnew");
    await expect(page.getByRole("button", { name: "Continue with GitHub" })).toBeVisible();
    await expect(page.getByLabel("Email me a sign-in link")).toBeVisible();
    await expect(page.getByRole("link", { name: "Open the sample roadmap" })).toHaveAttribute("href", `/r/${SAMPLE_ID}`);
    await page.waitForTimeout(400);
    await page.screenshot({ path: `${SHOTS}/08-sign-in-desktop.png` });
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${SHOTS}/08-sign-in-phone.png` });
  });

  test("email link: asks for a valid address, sends the link, says to check email; a rate limit is explained", async ({ page }) => {
    const calls = await mockSupabase(page);
    await page.goto("/sign-in?next=%2Fnew");
    await page.getByRole("button", { name: "Send me a link" }).click();
    await expect(alert(page, "Please type your email address.")).toBeVisible();
    await page.getByLabel("Email me a sign-in link").fill("not-an-email");
    await page.getByRole("button", { name: "Send me a link" }).click();
    await expect(alert(page, "Please type your email address.")).toBeVisible();
    expect(calls.otp).toHaveLength(0);

    await page.getByLabel("Email me a sign-in link").fill("ada@example.com");
    await page.getByRole("button", { name: "Send me a link" }).click();
    await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();
    await expect(page.getByText("ada@example.com")).toBeVisible();
    expect(calls.otp).toHaveLength(1);
    expect(calls.otp[0]!.body.email).toBe("ada@example.com");
    expect(calls.otp[0]!.url.searchParams.get("redirect_to")).toBe("http://localhost:3000/auth/callback");      // the allow-listed address, with no ?next= (that is remembered instead)
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${SHOTS}/08-check-your-email-desktop.png` });
  });

  test("email link: too many requests gives a plain message", async ({ page }) => {
    await mockSupabase(page, { otpStatus: 429 });
    await page.goto("/sign-in");
    await page.getByLabel("Email me a sign-in link").fill("ada@example.com");
    await page.getByRole("button", { name: "Send me a link" }).click();
    await expect(alert(page, "Too many sign-in emails")).toBeVisible();
  });

  test("GitHub round trip: back from GitHub, the code is swapped for a session and the remembered page opens", async ({ page }) => {
    const calls = await mockSupabase(page);
    await stripBearerFromApiCalls(page);
    await page.goto("/sign-in?next=%2Fnew");
    await page.getByRole("button", { name: "Continue with GitHub" }).click();
    await expect(page).toHaveURL(/\/new$/, { timeout: 20000 });
    expect(calls.token).toBe(1);                                                         // exactly one exchange, even though dev mode runs effects twice
    await expect(page.locator("summary[aria-label='Account menu for Ada Lovelace']")).toBeVisible();
    expect(await session(page)).toContain(ADA.id);
  });

  test("a sign-in link that does not work, one opened in another browser, and a refused sign-in each get a clear screen", async ({ page }) => {
    await mockSupabase(page, { tokenFails: true });
    await page.goto("/auth/callback?code=whatever");                                     // no code verifier in this browser: the "same browser" case
    await expect(alert(page, "same browser")).toBeVisible({ timeout: 15000 });
    await page.screenshot({ path: `${SHOTS}/08-callback-error-desktop.png` });
    await expect(page.getByRole("link", { name: "Back to sign-in" })).toHaveAttribute("href", "/sign-in");

    await page.goto("/auth/callback?error=access_denied&error_description=User+denied");
    await expect(alert(page, "cancelled or refused")).toBeVisible();
    await expect(page.getByText("User denied")).toHaveCount(0);                          // provider text is never echoed onto the page

    await page.goto("/auth/callback");
    await expect(alert(page, "nothing to finish")).toBeVisible();
  });

  test("the public sample opens without signing in, and each done box leads to sign-in", async ({ page }) => {
    await mockSupabase(page);
    await anonymousAnswers(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`/r/${SAMPLE_ID}`);
    await expect(page.getByText("You are looking at the public sample.")).toBeVisible({ timeout: 20000 });
    await expect(page.getByText("Sample (read-only) ·")).toBeVisible();
    await page.getByRole("tab", { name: "Path" }).click();
    const first = page.getByRole("link", { name: /^Sign in to mark .* as done$/ }).first();
    await expect(first).toHaveAttribute("href", `/sign-in?next=%2Fr%2F${SAMPLE_ID}`, { timeout: 20000 });
    await expect(page.getByRole("checkbox")).toHaveCount(0);                                     // no box that does nothing
    await expect(page.getByRole("link", { name: "Sign in to save your progress" })).toHaveAttribute("href", `/sign-in?next=%2Fr%2F${SAMPLE_ID}`);
    await page.waitForTimeout(500);
    await page.screenshot({ path: `${SHOTS}/08-sample-signed-out-desktop.png` });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(500);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    await page.screenshot({ path: `${SHOTS}/08-sample-signed-out-phone.png` });
  });

  test("a roadmap the API refuses with 401 sends you to sign-in and comes back to it", async ({ page }) => {
    await mockSupabase(page);
    await page.route(/:8000\/roadmaps\/aaaaaaaa-0000-4000-8000-000000000001/, (route) => route.fulfill({ status: 401, json: { detail: "Please sign in to open this roadmap." } }));
    await page.goto("/r/aaaaaaaa-0000-4000-8000-000000000001");
    await expect(page).toHaveURL(/\/sign-in\?next=%2Fr%2Faaaaaaaa-0000-4000-8000-000000000001$/, { timeout: 15000 });
  });
});

/**
 * What the server answers an ANONYMOUS visitor: no ticks. (The local backend runs with the dev bypass, which would otherwise answer a token-less
 * request as the developer and show the developer's own ticks. The real anonymous answer is checked by the backend tests and scripts.smoke_ownership_db.)
 */
async function anonymousAnswers(page: Page) {
  const none = { done: 0, total: 26, percent: 0, done_concept_ids: [] };
  await page.route(new RegExp(`:8000/roadmaps/${SAMPLE_ID}$`), async (route) => route.fulfill({ json: { ...(await (await route.fetch()).json()), progress: none } }));
  await page.route(new RegExp(`:8000/roadmaps/${SAMPLE_ID}/path`), async (route) => {
    const path = await (await route.fetch()).json();
    await route.fulfill({ json: { ...path, progress: none, steps: path.steps.map((s: object) => ({ ...s, done: false })) } });
  });
}

/** For a test that starts signed out and signs in during the test: the app will then send the (fake) token, which the real local backend would reject, so remove it like `signedIn` does. */
async function stripBearerFromApiCalls(page: Page) {
  await page.route("https://avatars.githubusercontent.com/**", (route) => route.fulfill({ status: 404, body: "" }));
  await page.route((url) => url.port === "8000", (route) => { const h = { ...route.request().headers() }; delete h.authorization; return route.continue({ headers: h }); });
}

test.describe("signed in", () => {
  test("open-redirect attempts through ?next= land on My roadmaps; a safe one is honoured", async ({ page }) => {
    await signedIn(page);
    await mockSupabase(page);
    for (const evil of ["//evil.com", "https://evil.com", "/\\evil.com", "javascript:alert(1)"]) {
      await page.goto(`/sign-in?next=${encodeURIComponent(evil)}`);
      await expect(page).toHaveURL(/\/roadmaps$/, { timeout: 15000 });
    }
    await page.goto("/sign-in?next=%2Fnew");
    await expect(page).toHaveURL(/\/new$/, { timeout: 15000 });
  });

  test("the API gets the bearer token; the account menu shows who you are", async ({ page }) => {
    const api = await signedIn(page);
    await mockSupabase(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.route(/:8000\/roadmaps$/, (route) => route.fulfill({ json: { roadmaps: [] } }));
    await page.goto("/roadmaps");
    await expect(page.getByTestId("empty-roadmaps")).toBeVisible({ timeout: 15000 });
    await page.goto(`/r/${SAMPLE_ID}`);
    await expect(page.getByText("Sample (read-only) ·")).toBeVisible({ timeout: 20000 });
    expect(api.authHeaders.filter((h) => h === `Bearer ${TOKEN}`).length).toBeGreaterThan(0);          // sent on real API calls (this one is recorded before it is removed for the local bypass)
    await expect(page.getByText("You are looking at the public sample.")).toHaveCount(0);              // signed in: no sign-in nudge

    await page.locator("summary[aria-label^='Account menu']").click();
    await expect(page.getByTestId("user-name")).toHaveText("Ada Lovelace");
    await expect(page.getByText("ada@example.com")).toBeVisible();
    await expect(page.getByLabel(/Keep my API key on this device/)).not.toBeChecked();
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${SHOTS}/08-account-menu-desktop.png` });
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("user-name")).toBeHidden();
  });

  test("sign out removes the saved API key by default, forgets the session and returns to the landing page", async ({ page }) => {
    await signedIn(page);
    const calls = await mockSupabase(page);
    await page.goto("/settings");
    await saveKey(page);
    await page.reload();
    await page.locator("summary[aria-label^='Account menu']").click();
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/localhost:3000\/$/, { timeout: 15000 });
    expect(calls.logout).toBe(1);
    expect(await session(page)).toBeNull();
    expect(JSON.parse((await page.evaluate(settingsKey))!).state.keys).toEqual({});                        // the key is gone
    await expect(page.getByRole("link", { name: "Sign in" }).first()).toBeVisible();
    await page.goto("/roadmaps");
    await expect(page).toHaveURL(/\/sign-in/, { timeout: 15000 });                                         // and the private page is closed again
  });

  test("sign out keeps the API key when 'Keep my API key on this device' is ticked", async ({ page }) => {
    await signedIn(page);
    await mockSupabase(page);
    await page.goto("/settings");
    await saveKey(page);
    await page.reload();
    await page.locator("summary[aria-label^='Account menu']").click();
    await page.getByLabel(/Keep my API key on this device/).check();
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/localhost:3000\/$/, { timeout: 15000 });
    expect(JSON.parse((await page.evaluate(settingsKey))!).state.keys).toEqual({ gemini: "AIza-test-key" });
    expect(await session(page)).toBeNull();
  });

  test("a 401 from the API signs this device out and opens sign-in", async ({ page }) => {
    await signedIn(page);
    await mockSupabase(page);
    await page.route(/:8000\/roadmaps$/, (route) => route.fulfill({ status: 401, json: { detail: "Invalid or expired login. Please sign in again." } }));
    await page.goto("/roadmaps");
    await expect(page).toHaveURL(/\/sign-in\?next=%2Froadmaps$/, { timeout: 15000 });
    await expect.poll(() => session(page)).toBeNull();
  });

  test("the header on a phone: sign-in state fits in 390 px", async ({ page }) => {
    await signedIn(page);
    await mockSupabase(page);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.route(/:8000\/roadmaps$/, (route) => route.fulfill({ json: { roadmaps: [] } }));
    await page.goto("/roadmaps");
    await expect(page.getByTestId("empty-roadmaps")).toBeVisible({ timeout: 15000 });
    await expect(page.locator("summary[aria-label^='Account menu']")).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${SHOTS}/08-header-signed-in-phone.png` });
  });
});

test.describe("landing page", () => {
  test("signed out it offers Sign in; signed in it shows the avatar (desktop and phone)", async ({ page }) => {
    await mockSupabase(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");
    await expect(page.getByRole("link", { name: "Sign in", exact: true }).first()).toBeVisible();
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${SHOTS}/08-landing-signed-out-phone.png` });
  });

  test("signed in, the landing nav shows the avatar", async ({ page }) => {
    await signedIn(page);
    await mockSupabase(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");
    await expect(page.locator("summary[aria-label^='Account menu']")).toBeVisible({ timeout: 15000 });
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });
});
