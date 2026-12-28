/**
 * 16-projects.spec.ts - the project screens on a laptop and a phone: adding a repository or a description, progress, the question chains with
 * their labels and links, "Generate more", "My real reason was", a failure with "Continue", and what hostile content looks like.
 * The whole API is mocked. The project shown is tests/fixtures/project-view.json, which a backend test proves is what the server answers for
 * a made-up repository (backend/tests/test_project_screen_fixture.py).
 * Pictures go to PROJECT_SHOTS (default test-output/projects/).
 */
import { expect, test, type Page } from "@playwright/test";
import { signedIn } from "./auth";
import fixture from "../fixtures/project-view.json";
import type { ProjectView } from "../../lib/schemas";

const DIR = process.env.PROJECT_SHOTS ?? "../test-output/projects";
const SIZES = { laptop: { width: 1366, height: 768 }, phone: { width: 390, height: 844 } };
const view = fixture as ProjectView;
const KEY = "AIza-test-key-not-real";

type Server = {
  project: ProjectView; posts: { path: string; body: unknown; key: string | undefined }[]; max: number; list: number;
  refuse: Record<string, { status: number; detail: string }>; errors: string[];
};

async function open(page: Page, viewport: { width: number; height: number }, path: string, options: { key?: boolean; project?: ProjectView; count?: number; off?: boolean } = {}): Promise<Server> {
  const server: Server = { project: structuredClone(options.project ?? view), posts: [], max: 5, list: options.count ?? 1, refuse: {}, errors: [] };
  page.on("pageerror", (e) => server.errors.push(e.message));
  page.on("dialog", (d) => { server.errors.push(`a script ran: ${d.message()}`); void d.dismiss(); });
  await signedIn(page);
  if (options.key !== false)
    await page.addInitScript((key) => localStorage.setItem("studygraph.settings.v1", JSON.stringify({ state: { provider: "gemini", keys: { gemini: key }, choices: {} }, version: 0 })), KEY);
  await page.route((url) => url.port === "8000", (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const p = url.pathname;
    const refused = server.refuse[`${request.method()} ${p.replace(/\/[0-9a-f-]{36}/g, "/:id")}`];
    if (request.method() === "POST") server.posts.push({ path: p, body: request.postDataJSON(), key: request.headers()["x-llm-key"] });
    if (refused) return route.fulfill({ status: refused.status, json: { detail: refused.detail } });
    if (request.method() === "POST" && p.endsWith("/reason")) {
      const question = server.project.chains.flatMap((c) => c.questions).find((q) => p.includes(q.id))!;
      Object.assign(question, { my_reason: (request.postDataJSON() as { reason: string }).reason, answer: "I wanted something I could run on my own laptop with nothing else to set up. That ties the search to one program." });
      return route.fulfill({ json: question });
    }
    if (request.method() === "POST") {
      server.project = { ...server.project, job: { id: "job-2", status: "running", stage: "writing", error: null, nothing_new: [] } };
      return route.fulfill({ status: 202, json: { project_id: view.id, job_id: "job-2" } });
    }
    if (p === "/projects/repos")
      return route.fulfill({ json: { repos: [
        { name: "notes-search", full_name: "asha-example/notes-search", description: "Search over my study notes", language: "Python", fork: false, pushed_at: "2026-11-02T10:00:00Z" },
        { name: "a-repository-with-a-very-long-name-that-has-to-wrap-on-a-phone-screen", full_name: "asha-example/long", description: "<img src=x onerror=alert(1)>", language: "TypeScript", fork: true, pushed_at: "2026-10-01T10:00:00Z" },
      ] } });
    if (p === "/projects")
      return route.fulfill({ json: { max_projects: server.max, projects: Array.from({ length: server.list }, (_, i) => ({
        id: i === 0 ? view.id : `b0000000-0000-4000-8000-00000000000${i}`, name: i === 0 ? view.name : `Project ${i + 1}`, kind: "repo", repo_url: view.repo_url,
        questions: 30, created_at: "2026-12-20T10:00:00Z",
      })) } });
    if (p === `/projects/${view.id}`) return route.fulfill({ json: server.project });
    if (p === "/me") return route.fulfill({ json: { email: "ada@example.com", email_verified: true, invited: true } });
    if (p === "/roadmaps") return route.fulfill({ json: { roadmaps: [] } });
    if (p === "/health") return route.fulfill({ json: { status: "ok", projects: !options.off } });
    return route.abort();
  });
  await page.setViewportSize(viewport);
  await page.goto(path);
  return server;
}

const noSideScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const shot = async (page: Page, name: string, fullPage = false) => { await page.waitForTimeout(400); await page.screenshot({ path: `${DIR}/${name}.png`, fullPage }); };
const chains = (page: Page) => page.getByRole("navigation", { name: "Question chains" });
const question = (page: Page, text: string) => page.locator("li").filter({ has: page.locator("summary", { hasText: text }) }).first();
const WHY = "Why did you use FAISS for the search?";

async function openChain(page: Page, title: string) {
  await chains(page).getByRole("button", { name: title }).click();
  await expect(page.getByRole("heading", { level: 2, name: title })).toBeVisible();
}

for (const [size, viewport] of Object.entries(SIZES)) {
  test(`adding a repository, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, "/projects");
    await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole("list", { name: "Your projects" })).toContainText("30 questions");
    const notice = page.getByRole("list", { name: "Before you start" });
    for (const words of ["keep none of them", "can miss something", "Google may use and read it", "About 8 model calls"]) await expect(notice).toContainText(words);
    const go = page.getByRole("button", { name: "Read it and write questions" });
    await expect(go).toBeDisabled();
    await page.getByLabel("GitHub user name").fill("asha-example");
    await page.getByRole("button", { name: "List public repositories" }).click();
    await expect(page.getByRole("list", { name: "Public repositories" }).getByRole("listitem")).toHaveCount(2);
    await expect(page.getByText("<img src=x onerror=alert(1)>")).toBeVisible();          // shown as the text it is
    await page.getByRole("radio").first().check();
    await page.getByLabel("Your part (optional)").fill("I wrote the search in app/.");
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-1-add-repository`, true);
    await go.click();
    await expect(page).toHaveURL(new RegExp(`/projects/${view.id}$`));
    expect(server.posts).toEqual([{ path: "/projects", body: { kind: "repo", repo: "asha-example/notes-search", my_part: "I wrote the search in app/." }, key: KEY }]);
    expect(server.errors).toEqual([]);
  });

  test(`describing a project, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, "/projects", { count: 0 });
    await page.getByRole("button", { name: "Describe a project" }).click();
    const go = page.getByRole("button", { name: "Read it and write questions" });
    await page.getByLabel("Project name").fill("Notes app");
    await page.getByLabel("What problem did it solve?").fill("Finding things in my notes took too long.");
    await page.getByLabel("What was your part?").fill("I wrote the search.");
    await expect(go).toBeDisabled();
    await page.getByLabel("Which tools did you use, and why?").fill("Python and FAISS, because it needs no server.");
    await expect(go).toBeEnabled();
    await expect(page.getByRole("list", { name: "Before you start" })).not.toContainText("GitHub");
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-2-describe`, true);
    await go.click();
    await expect(page).toHaveURL(new RegExp(`/projects/${view.id}$`));
    expect((server.posts[0]!.body as { kind: string }).kind).toBe("description");
  });

  test(`the question chains, labels, links and secrets, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/projects/${view.id}`);
    await expect(page.getByRole("heading", { level: 1, name: view.name })).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole("alert").filter({ hasText: "keys or passwords" })).toContainText("app/settings.py, line 4");
    await expect(page.getByText("2 quotes the model gave were not in the files")).toBeVisible();
    await expect(chains(page).getByRole("button")).toHaveCount(6);
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-3-project`, true);

    await openChain(page, "Each important design decision");
    if (size === "phone") await expect(chains(page)).toBeHidden();
    const first = question(page, WHY);
    await expect(first).toContainText("Your repo says why");
    await expect(first.getByText("I used FAISS because")).toBeHidden();                 // answers start folded
    await first.locator("summary").click();
    await expect(first.getByText("I used FAISS because")).toBeVisible();
    const links = first.getByRole("list", { name: "Where this comes from" }).getByRole("link");
    await expect(links.first()).toHaveAttribute("href", /^https:\/\/github\.com\/asha-example\/notes-search\/blob\/[0-9a-f]{40}\/README\.md\?plain=1#L6-L6$/);
    const second = question(page, "Why does the search keep answers in a cache?");
    await second.locator("summary").click();
    await expect(second).toContainText("Seen in the code");
    await expect(second).toContainText("No reason was found in the files I read.");
    await expect(second).toContainText("An honest way to defend it");
    await expect(question(page, "Why did you write it as a program")).toContainText("No reason found");
    for (const invented of ["99%", "attacker", "40 ms", "it was the fastest"]) await expect(page.locator("body")).not.toContainText(invented);
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-4-answers`, true);
    if (size === "phone") {
      await page.getByRole("button", { name: "← Chains" }).click();
      await expect(chains(page)).toBeVisible();
      await shot(page, `${size}-4b-chains`);
    }
    await page.getByText("What was found", { exact: true }).click();
    await expect(page.locator("pre").first()).toBeVisible();
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-5-what-was-found`, true);
    expect(server.errors).toEqual([]);
  });

  test(`my real reason was, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/projects/${view.id}`);
    await openChain(page, "Each important design decision");
    const item = question(page, "Why does the search keep answers in a cache?");
    await item.locator("summary").click();
    await item.getByRole("button", { name: "My real reason was…" }).click();
    await expect(item.getByRole("button", { name: "Rewrite the answer" })).toBeDisabled();
    await item.getByRole("textbox").fill("I wanted the second ask to be instant.");
    await expect(item).toContainText("1 model call with your key");
    await shot(page, `${size}-6-my-reason`);
    server.refuse["POST /projects/:id/questions/:id/reason"] = { status: 502, detail: "The model did not answer. Try again." };
    await item.getByRole("button", { name: "Rewrite the answer" }).click();
    await expect(item.getByRole("alert")).toContainText("did not answer");
    delete server.refuse["POST /projects/:id/questions/:id/reason"];
    await item.getByRole("button", { name: "Rewrite the answer" }).click();
    await expect(item).toContainText("Your reason");
    await expect(item).toContainText("You said: I wanted the second ask to be instant.");
    await expect(item).not.toContainText("No reason was found");
    await shot(page, `${size}-7-reason-used`);
    expect(server.posts.at(-1)!.key).toBe(KEY);
  });

  test(`blanks are marked, and a chain with nothing new says so, ${size}`, async ({ page }) => {
    const none = structuredClone(view);
    none.job = { id: "job-1", status: "done", stage: "done", error: null, nothing_new: ["scale"] };
    const server = await open(page, viewport, `/projects/${view.id}`, { project: none });
    await openChain(page, "How it scales");
    await expect(page.getByText("Nothing new was found for this chain")).toBeVisible();
    const first = page.getByRole("region", { name: "How it scales" }).locator("li").first();
    await first.locator("summary").click();
    await expect(first.locator("mark").first()).toContainText("[Your ");
    await expect(first).toContainText("Fill in the marked blanks");
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-11-blanks-and-nothing-new`, true);
    expect(server.errors).toEqual([]);
  });

  test(`generate more says the cost first, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/projects/${view.id}`);
    await openChain(page, "How it scales");
    await page.getByRole("button", { name: "Generate more" }).click();
    await expect(page.getByText("This makes 1 model call with your key and reads 5 files from GitHub again")).toBeVisible();
    await page.getByRole("button", { name: "Cancel" }).click();
    expect(server.posts).toEqual([]);
    await page.getByRole("button", { name: "Generate more" }).click();
    await page.getByRole("button", { name: "Yes, generate more" }).scrollIntoViewIfNeeded();
    await shot(page, `${size}-8-generate-more`);
    await page.getByRole("button", { name: "Yes, generate more" }).click();
    await expect(page.getByText("This takes a few minutes.")).toBeVisible();
    expect(server.posts).toEqual([{ path: `/projects/${view.id}/questions`, body: { chain: "scale" }, key: KEY }]);
  });

  test(`while it is being written, and after it stops, ${size}`, async ({ page }) => {
    const half = structuredClone(view);
    half.complete = false;
    half.chains = half.chains.map((c, i) => (i < 2 ? c : { ...c, questions: [], more_allowed: false }));
    half.job = { id: "job-1", status: "running", stage: "writing", error: null, nothing_new: [] };
    const server = await open(page, viewport, `/projects/${view.id}`, { project: half });
    await expect(page.getByText("Writing questions (2 of 6 chains)")).toBeVisible({ timeout: 20000 });
    await shot(page, `${size}-9-writing`);
    server.project = { ...half, job: { id: "job-1", status: "failed", stage: "writing", error: "GitHub's hourly request limit for this server is used up. Try again in about 20 minutes.", nothing_new: [] } };
    await expect(page.getByText("Try again in about 20 minutes")).toBeVisible({ timeout: 10000 });         // the page asks again by itself
    await expect(chains(page)).toContainText("Not written yet");
    await shot(page, `${size}-10-stopped`);
    await page.getByRole("button", { name: "Continue" }).click();
    expect(server.posts.map((x) => x.path)).toEqual([`/projects/${view.id}/continue`]);
    expect(await noSideScroll(page)).toBe(true);
  });
}

test("a repository that is private or deleted says so", async ({ page }) => {
  const gone: ProjectView = { ...view, files_read: [], findings: [], secrets: [], complete: false, chains: view.chains.map((c) => ({ ...c, questions: [], more_allowed: false })),
    job: { id: "j", status: "failed", stage: "reading", error: "We could not find a public repository with that name. It may be private, deleted or misspelt.", nothing_new: [] } };
  await open(page, SIZES.phone, `/projects/${view.id}`, { project: gone });
  await expect(page.getByText("It may be private, deleted or misspelt.")).toBeVisible({ timeout: 20000 });
  await shot(page, "phone-11-not-found");
});

test("without a key nothing can be started, and five projects are the most", async ({ page }) => {
  await open(page, SIZES.laptop, "/projects", { key: false });
  await expect(page.getByText("You have not set an API key yet.")).toBeVisible({ timeout: 20000 });
  await page.getByLabel("Or paste the repository").fill("asha-example/notes-search");
  await expect(page.getByRole("button", { name: "Read it and write questions" })).toBeDisabled();
  const full = await page.context().newPage();
  await open(full, SIZES.laptop, "/projects", { count: 5 });
  await expect(full.getByText("You have 5 projects, which is the most.")).toBeVisible({ timeout: 20000 });
  await expect(full.getByRole("button", { name: "Read it and write questions" })).toHaveCount(0);
});

test("before the database is ready the page says so", async ({ page }) => {
  await signedIn(page);
  await page.route((url) => url.port === "8000", (route) => new URL(route.request().url()).pathname === "/projects"
    ? route.fulfill({ status: 503, json: { detail: "Projects are not switched on yet on this server." } }) : route.fulfill({ json: { roadmaps: [] } }));
  await page.goto("/projects");
  await expect(page.getByText("Projects are not switched on yet on this server.")).toBeVisible({ timeout: 20000 });
});

for (const [size, viewport] of Object.entries(SIZES)) {
  test(`the menu shows Projects only when the server has it switched on, ${size}`, async ({ page }) => {
    const menu = page.getByRole("navigation", { name: "Main" });
    await open(page, viewport, "/settings/data", { off: true });
    await expect(menu.getByRole("link", { name: /^New/ })).toBeVisible({ timeout: 20000 });        // Settings is inside the phone's menu
    await page.waitForLoadState("networkidle");
    await expect(menu.getByRole("link", { name: "Projects" })).toHaveCount(0);
    const on = await page.context().newPage();
    await open(on, viewport, "/settings/data");
    await expect(on.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Projects" })).toBeVisible({ timeout: 20000 });
  });
}

