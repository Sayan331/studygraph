/**
 * 15-my-data.spec.ts - the "My data" page on a laptop and a phone: what is listed, the two confirmation boxes, what happens after a delete and
 * after a refused one, and a signed-out visitor. The whole API is mocked, so no delete ever reaches a server.
 * Pictures go to MY_DATA_SHOTS (default test-output/my-data/).
 */
import { expect, test, type Page } from "@playwright/test";
import { signedIn, TOKEN } from "./auth";
import type { MyData, StoredRoadmap } from "../../lib/schemas";

const DIR = process.env.MY_DATA_SHOTS ?? "../test-output/my-data";
const SIZES = { laptop: { width: 1366, height: 768 }, phone: { width: 390, height: 844 } };

const roadmap = (id: string, title: string, over: Partial<StoredRoadmap> = {}): StoredRoadmap => ({
  id, title, created_at: "2026-12-20T10:00:00Z", kept: "", modules: 7, concepts: 31, ticks: 4, jobs: 3, study_profile: true, resources: true, is_project: false, projects: [], ...over,
});
const RAG = roadmap("aaaaaaaa-0000-4000-8000-000000000001", "Retrieval-augmented generation");
const FAILED = roadmap("aaaaaaaa-0000-4000-8000-000000000002", "machine learning and AI", { modules: 0, concepts: 0, ticks: 0, jobs: 1, study_profile: false, resources: false });
const CURATED = roadmap("aaaaaaaa-0000-4000-8000-000000000003", "ML and AI engineer roadmap", { kept: "curated", modules: 109, concepts: 493, ticks: 2, jobs: 0, study_profile: false });
const SAMPLE = roadmap("aaaaaaaa-0000-4000-8000-000000000004", "RAG sample", { kept: "public", ticks: 0 });
const ALL: MyData = { can_delete: true, roadmaps: [RAG, FAILED, CURATED, SAMPLE], other_ticks: 3, deleted: 1 };

type Server = { data: MyData; deletes: { path: string; token: string | undefined }[]; reads: number; refuse?: { status: number; detail: string } };

async function open(page: Page, viewport: { width: number; height: number }, data: MyData = ALL, projects = false): Promise<Server> {
  const server: Server = { data: structuredClone(data), deletes: [], reads: 0 };
  await signedIn(page);
  await page.route((url) => url.port === "8000", (route) => {
    const request = route.request();
    const p = new URL(request.url()).pathname;
    if (request.method() === "DELETE") {
      server.deletes.push({ path: p, token: request.headers().authorization });
      if (server.refuse) return route.fulfill({ status: server.refuse.status, json: { detail: server.refuse.detail } });
      const one = p.match(/^\/roadmaps\/([^/]+)\/content$/)?.[1];
      const gone = server.data.roadmaps.filter((r) => r.kept === "" && (!one || r.id === one));
      server.data = { ...server.data, roadmaps: server.data.roadmaps.filter((r) => !gone.includes(r)), deleted: server.data.deleted + gone.length,
                      other_ticks: one ? server.data.other_ticks : 0 };
      if (!one) server.data.roadmaps = server.data.roadmaps.map((r) => ({ ...r, ticks: 0 }));
      return route.fulfill({ json: { roadmaps: gone.length } });
    }
    if (p === "/me/data") { server.reads++; return route.fulfill({ json: server.data }); }
    if (p === "/me") return route.fulfill({ json: { email: "ada@example.com", email_verified: true, invited: true } });
    if (p === "/roadmaps") return route.fulfill({ json: { roadmaps: [] } });
    if (p === "/models") return route.abort();
    if (p === "/health") return route.fulfill({ json: { status: "ok", projects } });
    return route.abort();
  });
  await page.setViewportSize(viewport);
  await page.goto("/settings/data");
  await expect(page.getByRole("heading", { level: 1, name: "My data" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Your roadmaps" })).toBeVisible({ timeout: 20000 });
  return server;
}

const card = (page: Page, title: string) => page.getByRole("list", { name: "Stored roadmaps" }).getByRole("listitem", { name: title, exact: true });
const box = (page: Page) => page.getByRole("dialog");
const noSideScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const shot = async (page: Page, name: string, fullPage = false) => { await page.waitForTimeout(400); await page.screenshot({ path: `${DIR}/${name}.png`, fullPage }); };
const inView = (page: Page) => box(page).evaluate((e) => { const r = e.getBoundingClientRect(); return r.left >= 0 && r.top >= 0 && r.right <= window.innerWidth && r.bottom <= window.innerHeight; });

for (const [size, viewport] of Object.entries(SIZES)) {
  test(`what is stored, and deleting one roadmap, ${size}`, async ({ page }) => {
    const server = await open(page, viewport);
    await expect(card(page, RAG.title)).toContainText("7 modules with 31 concepts");
    await expect(card(page, RAG.title)).toContainText("Your study profile");
    await expect(card(page, FAILED.title)).toContainText("1 job record");
    for (const protectedOne of [CURATED, SAMPLE]) {
      await expect(card(page, protectedOne.title)).toContainText("cannot be deleted here, not even by its owner");
      await expect(card(page, protectedOne.title).getByRole("button")).toHaveCount(0);
    }
    await expect(page.getByText("You also have 3 ticks on public roadmaps.")).toBeVisible();
    await expect(page.getByText("1 roadmap already deleted.")).toBeVisible();
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-1-my-data`, true);

    await card(page, RAG.title).getByRole("button", { name: "Delete this roadmap's content" }).click();
    await expect(box(page)).toContainText("This cannot be undone.");
    await expect(box(page)).toContainText("Empty rows with their dates and counts");
    await expect(box(page)).toContainText("backups made by hand");
    expect(await inView(page)).toBe(true);
    await shot(page, `${size}-2-confirm-one`);
    await box(page).getByRole("button", { name: "Cancel" }).click();
    await expect(box(page)).toHaveCount(0);
    await card(page, RAG.title).getByRole("button", { name: "Delete this roadmap's content" }).click();
    await page.keyboard.press("Escape");
    await expect(box(page)).toHaveCount(0);
    expect(server.deletes).toEqual([]);                                          // neither way of saying no sends anything

    await card(page, RAG.title).getByRole("button", { name: "Delete this roadmap's content" }).click();
    await box(page).getByRole("button", { name: "Yes, delete it" }).click();
    await expect(page.getByText("The roadmap's content has been deleted.")).toBeVisible();
    await expect(box(page)).toHaveCount(0);
    await expect(card(page, RAG.title)).toHaveCount(0);
    await expect(card(page, FAILED.title)).toBeVisible();
    expect(server.deletes).toEqual([{ path: `/roadmaps/${RAG.id}/content`, token: `Bearer ${TOKEN}` }]);
    await shot(page, `${size}-3-one-deleted`);
  });

  test(`delete everything, ${size}`, async ({ page }) => {
    const server = await open(page, viewport);
    await page.getByRole("button", { name: "Delete everything", exact: true }).click();
    for (const words of ["This cannot be undone.", "Empty rows with their dates and counts", "backups made by hand", "Your sign-in account", "Public and curated roadmaps.", "also the ones on public roadmaps"])
      await expect(box(page)).toContainText(words);
    expect(await inView(page)).toBe(true);
    await shot(page, `${size}-4-confirm-everything`);
    await box(page).getByRole("button", { name: "Cancel" }).click();
    expect(server.deletes).toEqual([]);

    await page.getByRole("button", { name: "Delete everything", exact: true }).click();
    const go = box(page).getByRole("button", { name: "Yes, delete everything" });
    const word = box(page).getByLabel("Type DELETE to confirm");
    await expect(word).toHaveValue("");                                           // typed words do not survive closing the box
    for (const wrong of ["", "delete", "DELET", "DELETE ME"]) {
      await word.fill(wrong);
      await expect(go).toBeDisabled();
    }
    await word.press("Enter");                                                    // Enter in the box sends nothing either
    expect(server.deletes).toEqual([]);
    await word.fill("DELETE");
    await expect(go).toBeEnabled();
    await shot(page, `${size}-4b-confirm-typed`);
    await go.click();
    await expect(page.getByText("Everything that could be deleted has been deleted.")).toBeVisible();
    await expect(card(page, CURATED.title)).toBeVisible();                        // the public and curated ones stay
    await expect(card(page, SAMPLE.title)).toBeVisible();
    await expect(page.getByRole("list", { name: "Stored roadmaps" }).getByRole("listitem", { name: RAG.title })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Delete everything", exact: true })).toBeDisabled();   // nothing of yours is left
    expect(server.deletes.map((d) => d.path)).toEqual(["/me/data"]);
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-5-everything-deleted`, true);
  });

  test(`a refused delete says why and removes nothing, ${size}`, async ({ page }) => {
    const server = await open(page, viewport);
    server.refuse = { status: 409, detail: "A job is still running. Wait for it to finish, then delete." };
    await card(page, RAG.title).getByRole("button", { name: "Delete this roadmap's content" }).click();
    await box(page).getByRole("button", { name: "Yes, delete it" }).click();
    await expect(box(page).getByRole("alert")).toHaveText("A job is still running. Wait for it to finish, then delete.");
    await shot(page, `${size}-6-refused`);
    await box(page).getByRole("button", { name: "Cancel" }).click();
    await expect(card(page, RAG.title)).toBeVisible();
    await expect(page.getByText("has been deleted")).toHaveCount(0);
    expect(server.reads).toBeGreaterThan(1);                                      // the list was read again, not guessed
  });
}

/** Everything a reader of the page can see or be read: the text of the whole body, an open box included. */
const words = (page: Page) => page.locator("body").innerText();

for (const [size, viewport] of Object.entries(SIZES)) {
  test(`while Projects is off, My data and both boxes do not speak of projects, ${size}`, async ({ page }) => {
    await open(page, viewport);
    await page.waitForLoadState("networkidle");
    expect(await words(page)).not.toMatch(/project/i);
    await card(page, RAG.title).getByRole("button", { name: "Delete this roadmap's content" }).click();
    await expect(box(page)).toContainText("This cannot be undone.");
    expect(await words(page)).not.toMatch(/project/i);
    await box(page).getByRole("button", { name: "Cancel" }).click();
    await page.getByRole("button", { name: "Delete everything", exact: true }).click();
    await expect(box(page)).toContainText("Every roadmap of yours that is not public");
    expect(await words(page)).not.toMatch(/project/i);
    await box(page).getByLabel("Type DELETE to confirm").fill("DELETE");
    await box(page).getByRole("button", { name: "Yes, delete everything" }).click();
    await expect(page.getByText("Everything that could be deleted has been deleted.")).toBeVisible();
    await expect(page.getByText("3 roadmaps already deleted.")).toBeVisible();
    expect(await words(page)).not.toMatch(/project/i);
    await shot(page, `${size}-7-projects-off`, true);
  });
}

test("while Projects is on, the page and the box name projects too", async ({ page }) => {
  await open(page, SIZES.laptop, ALL, true);
  await expect(page.getByText("Empties all your roadmaps and projects")).toBeVisible();
  await expect(page.getByText("1 roadmap or project already deleted.")).toBeVisible();
  await page.getByRole("button", { name: "Delete everything", exact: true }).click();
  await expect(box(page)).toContainText("Every roadmap and project of yours that is not public");
});

test("a project stored before Projects was switched off is still listed and named", async ({ page }) => {
  const project = roadmap("aaaaaaaa-0000-4000-8000-000000000005", "notes-search", {
    is_project: true, modules: 0, concepts: 0, ticks: 0, study_profile: false, resources: false,
    projects: [{ id: "p1", name: "notes-search", kind: "repo", findings: 2, questions: 3, reasons: 0 }],
  });
  await open(page, SIZES.laptop, { ...ALL, roadmaps: [RAG, project] });
  await expect(page.getByRole("list", { name: "Stored projects" })).toContainText("notes-search");
  await page.getByRole("button", { name: "Delete everything", exact: true }).click();
  await expect(box(page)).toContainText("Every roadmap and project of yours that is not public");
});

test("before the server can delete, the buttons are off and say so", async ({ page }) => {
  await open(page, SIZES.laptop, { ...ALL, can_delete: false });
  await expect(page.getByText("Deleting is not switched on yet on this server.")).toBeVisible();
  for (const button of await page.getByRole("button", { name: /^Delete/ }).all()) await expect(button).toBeDisabled();
});

test("Settings leads to My data", async ({ page }) => {
  await open(page, SIZES.phone);
  await page.goto("/settings");
  await page.getByRole("link", { name: "Open My data" }).click();
  await expect(page).toHaveURL(/\/settings\/data$/);
  await expect(page.getByRole("heading", { name: "Your roadmaps" })).toBeVisible();
});

test("a signed-out visitor is sent to sign in, and nothing is asked of the server", async ({ page }) => {
  const asked: string[] = [];
  await page.route((url) => url.port === "8000", (route) => { asked.push(new URL(route.request().url()).pathname); return route.abort(); });
  await page.goto("/settings/data");
  await expect(page).toHaveURL(/\/sign-in/, { timeout: 20000 });
  expect(asked.filter((p) => p.startsWith("/me/data"))).toEqual([]);
});
