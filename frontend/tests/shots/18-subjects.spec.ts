/**
 * 18-subjects.spec.ts - the subject form on a laptop and a phone: the form, the subjects with their reasons, the choice, "Add a subject", the
 * build, and what a built roadmap says about itself. Also: the switch off, an empty form, and hostile text shown as text.
 * The whole API is mocked. The answers are tests/fixtures/subjects.json, which a backend test proves is what the server answers for a made-up
 * form (backend/tests/test_subject_screen_fixture.py).
 * Pictures go to SUBJECT_SHOTS (default test-output/subjects/).
 */
import { expect, test, type Page } from "@playwright/test";
import { signedIn } from "./auth";
import fixture from "../fixtures/subjects.json";

const DIR = process.env.SUBJECT_SHOTS ?? "../test-output/subjects";
const SIZES = { laptop: { width: 1366, height: 768 }, phone: { width: 390, height: 844 } };
const KEY = "AIza-test-key-not-real";
const { ids } = fixture;
const MODULE = "b0000000-0000-4000-8000-00000000001f";

type Post = { path: string; body: any; key: string | undefined };
type Server = { posts: Post[]; errors: string[]; found: typeof fixture.found; plan: unknown; job: { kind: string; status: string } | null; on: boolean };

const concept = (id: string, slug: string, title: string, module_id: string) => ({
  id, slug, title, module_id, level: "core", description: `What ${title} is.`, why_it_matters: "It comes up in interviews.", relates_to_summary: "",
  key_terms: [], interview_questions: [], est_minutes: 30, market_weight: 0.5,
});
const step = (position: number, id: string, slug: string, title: string, module_id: string, built: boolean) => ({
  position, concept_id: id, concept_slug: slug, concept_title: title, module_id, level: "core", est_minutes: 30, gap: built, built, done: false, why_next: "",
  watch_minutes: 0, time_note: "", segments: [], videos: {},
  fallback: built ? [{ kind: "note", title: "In short", url: "", section: "", summary: `A short note on ${title}.`, source: "prepared" }] : [],
});
const ROADMAP = (job: Server["job"]) => ({
  id: ids.roadmap, title: "Zeta Alpha", topics: ["Alpha"], status: "ready", learner_profile: null,
  modules: [{ id: MODULE, title: "First", position: 1 }, { id: ids.extra_module, title: "For your job and projects", position: 2 }],
  concepts: [concept(ids.other, "alpha.one", "Quorble", MODULE), concept(ids.raised, "alpha.two", "Flimmet", MODULE),
    concept(ids.extra, "alpha.you-1", "Connection pooling", ids.extra_module)],
  edges: [{ source: "alpha.one", target: "alpha.two", kind: "prerequisite" }], study_order: ["alpha.one", "alpha.two", "alpha.you-1"], is_sample: false,
  latest_job: job ? { id: "job-1", kind: job.kind, status: job.status, stage: "fitting", updated_at: new Date().toISOString() } : null,
});
const PATH = { roadmap_id: ids.roadmap, steps: [step(1, ids.other, "alpha.one", "Quorble", MODULE, true), step(2, ids.raised, "alpha.two", "Flimmet", MODULE, true),
  step(3, ids.extra, "alpha.you-1", "Connection pooling", ids.extra_module, false)] };

async function open(page: Page, viewport: { width: number; height: number }, path: string, options: Partial<Pick<Server, "found" | "plan" | "job" | "on">> & { key?: boolean } = {}): Promise<Server> {
  const server: Server = { posts: [], errors: [], found: options.found ?? fixture.found, plan: options.plan ?? fixture.plan, job: options.job ?? null, on: options.on ?? true };
  page.on("pageerror", (e) => server.errors.push(e.message));
  page.on("dialog", (d) => { server.errors.push(`a script ran: ${d.message()}`); void d.dismiss(); });
  await signedIn(page);
  if (options.key !== false)
    await page.addInitScript((key) => localStorage.setItem("studygraph.settings.v1", JSON.stringify({ state: { provider: "gemini", keys: { gemini: key }, choices: {} }, version: 0 })), KEY);
  await page.route((url) => url.port === "8000", (route) => {
    const request = route.request();
    const p = new URL(request.url()).pathname;
    if (request.method() === "POST") server.posts.push({ path: p, body: request.postDataJSON(), key: request.headers()["x-llm-key"] });
    if (p === "/health") return route.fulfill({ json: { status: "ok", projects: false, subjects: server.on } });
    if (p === "/me") return route.fulfill({ json: { email: "ada@example.com", email_verified: true, invited: true } });
    if (p === "/roadmaps") return route.fulfill({ json: { roadmaps: [] } });
    if (p === "/subjects/find") return route.fulfill({ json: server.found });
    if (p === "/subjects/match") {
      const { name, existing } = request.postDataJSON() as { name: string; existing: string[] };
      const same = existing.find((e) => e.toLowerCase() === name.toLowerCase());
      return route.fulfill({ json: same ? { duplicate_of: same, subject: null }
        : { duplicate_of: null, subject: { name, reason_from: "added", quote: "", project: "", level: null, core: { kind: "none", options: [] } } } });
    }
    if (p === "/subjects/build") {
      const prepared = (request.postDataJSON() as { build: string }).build === "Alpha";
      server.job = prepared ? server.job : { kind: "generate", status: "running" };
      return route.fulfill({ status: 202, json: { roadmap_id: ids.roadmap, job_id: prepared ? null : "job-1", prepared } });
    }
    if (p === `/subjects/plans/${ids.roadmap}`) return route.fulfill({ json: server.plan });
    if (p === `/subjects/plans/${ids.roadmap}/personal`) {
      server.plan = fixture.plan;
      return route.fulfill({ status: 202, json: { roadmap_id: ids.roadmap, job_id: "job-1", prepared: true } });
    }
    if (p === `/roadmaps/${ids.roadmap}`) return route.fulfill({ json: ROADMAP(server.job) });
    if (p === `/roadmaps/${ids.roadmap}/path`) return route.fulfill({ json: PATH });
    if (p === `/roadmaps/${ids.roadmap}/prepare_estimate`) return route.fulfill({ json: { steps: 1, already_prepared: false, max_credits: 1, roadmap_credits_left: 12, roadmap_credit_cap: 12, cycle_credits_left: 40 } });
    if (p === "/jobs/job-1") return route.fulfill({ json: { id: "job-1", roadmap_id: ids.roadmap, kind: server.job?.kind ?? "build_stages", status: "running", stage: "profiler", counts: {}, error: null, error_kind: null, created_at: new Date().toISOString(), updated_at: new Date().toISOString() } });
    return route.abort();
  });
  await page.setViewportSize(viewport);
  await page.goto(path);
  return server;
}

const noSideScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const shot = async (page: Page, name: string, fullPage = true) => { await page.waitForTimeout(400); await page.screenshot({ path: `${DIR}/${name}.png`, fullPage }); };
const card = (page: Page, name: string) => page.getByRole("listitem").filter({ has: page.getByRole("combobox", { name: `Your level in ${name}` }) });
const find = async (page: Page) => {
  await page.getByLabel("Job description (optional)").fill("We are hiring a backend engineer. You will build REST APIs in Python.");
  await page.getByLabel("In your own words").fill("my Python is basic");
  await page.getByLabel("Subjects you already want (optional)").fill("Databases");
  await page.getByRole("button", { name: "Find my subjects" }).click();
  await expect(page.getByRole("heading", { name: "What you need" })).toBeVisible();
};

for (const [size, viewport] of Object.entries(SIZES)) {
  test(`form, subjects, choice and a prepared build, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, "/new");
    await expect(page.getByRole("button", { name: "Find my subjects" })).toBeVisible({ timeout: 20000 });
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-1-form`);
    await find(page);
    expect(server.posts[0]).toMatchObject({ path: "/subjects/find", key: KEY, body: { form: { wanted: ["Databases"], in_words: "my Python is basic", weekly_hours: 10, deadline: null } } });

    await expect(card(page, "Python")).toContainText("From the job description: “REST APIs in Python”");
    await expect(card(page, "Databases")).toContainText("You asked for it");
    await expect(card(page, "Alpha")).toContainText("Prepared");
    await expect(card(page, "Alpha")).toContainText("version 2 · 27 Dec 2026");
    await expect(card(page, "Alphy")).toContainText("Is it the one you mean?");
    await expect(card(page, "Alphy").getByRole("radio", { name: "Plan it separately" })).toBeChecked();
    await expect(page.getByRole("combobox", { name: "Your level in Python" })).toHaveValue("beginner");
    await expect(page.getByText("one subject at a time")).toBeVisible();
    await expect(card(page, "System Design")).toContainText("Usual for: backend engineer");
    await expect(page.getByText("Contact details and links were removed")).toBeVisible();
    await expect(page.getByText("left out")).toHaveCount(0);
    // first a plain list with levels and the question: no tick box and no "Add a subject" yet
    await expect(page.getByRole("checkbox")).toHaveCount(0);
    await expect(page.getByLabel("Add a subject")).toHaveCount(0);
    await shot(page, `${size}-2-subjects`);
    // nothing is chosen for the learner: no build until the question is answered and a subject ticked
    await expect(page.getByRole("button", { name: "Build", exact: true })).toBeDisabled();
    await page.getByRole("radio", { name: "Complete roadmap" }).check();
    await expect(page.getByRole("checkbox")).toHaveCount(0);
    await expect(page.getByLabel("Add a subject")).toHaveCount(0);
    await page.getByRole("radio", { name: "Only some subjects" }).check();
    await expect(page.getByRole("checkbox")).toHaveCount(6);
    await expect(page.getByText("Tick the subject you want built first.")).toBeVisible();
    await card(page, "Python").getByRole("checkbox").check();
    await expect(page.getByTestId("build-line")).toContainText("About 10 model calls, 1 on the slower model.");
    await page.getByRole("radio", { name: "Complete roadmap" }).check();
    await expect(page.getByTestId("build-line")).toContainText("6 subjects chosen. Building now: Databases. The other 5 come later.");
    await page.getByRole("radio", { name: "Only some subjects" }).check();
    await card(page, "Alpha").getByRole("checkbox").check();

    await page.getByLabel("Add a subject").fill("python");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(page.getByText("Already on the list as Python.")).toBeVisible();
    await page.getByLabel("Add a subject").fill("Git");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(card(page, "Git")).toContainText("You added it");
    await expect(card(page, "Git").getByRole("checkbox")).toBeChecked();

    await page.getByLabel("Build first").selectOption("Alpha");
    await expect(page.getByTestId("build-line")).toContainText("3 subjects chosen. Building now: Alpha. The other 2 come later.");
    await expect(page.getByTestId("build-line")).toContainText("Prepared, so it is ready at once. Then about 2 model calls");
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-3-choice`);

    await page.reload();                                                           // nothing is asked of the model again
    await expect(page.getByRole("button", { name: "Build Alpha" })).toBeVisible({ timeout: 20000 });
    expect(server.posts.filter((p) => p.path === "/subjects/find")).toHaveLength(1);
    await page.getByRole("button", { name: "Build Alpha" }).click();
    await page.waitForURL(`**/r/${ids.roadmap}`);
    const sent = server.posts.find((p) => p.path === "/subjects/build")!.body;
    expect(sent).toMatchObject({ scope: "some", build: "Alpha", use_core: null });
    expect(sent.subjects.filter((s: { ticked: boolean }) => s.ticked).map((s: { name: string }) => s.name)).toEqual(["Python", "Alpha", "Git"]);
    expect(server.errors).toEqual([]);
  });

  test(`a role with no subjects gets the usual ones, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, "/new", { found: fixture.found_role });
    await page.getByLabel("In your own words").fill("I want a full stack developer job", { timeout: 20000 });
    await page.getByRole("button", { name: "Find my subjects" }).click();
    await expect(card(page, "JavaScript")).toContainText("Usual for: full stack developer");
    await expect(page.getByText("Usual for: full stack developer")).toHaveCount(6);
    await expect(page.getByRole("checkbox")).toHaveCount(0);
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-7-role-only`);
    await page.getByRole("radio", { name: "Only some subjects" }).check();
    await card(page, "JavaScript").getByRole("checkbox").check();
    await page.getByRole("button", { name: "Build JavaScript" }).click();
    await page.waitForURL(`**/new?job=job-1&roadmap=${ids.roadmap}`);
    const sent = server.posts.find((p) => p.path === "/subjects/build")!.body;
    expect(sent.subjects[0]).toMatchObject({ name: "JavaScript", reason_from: "usual", usual_for: "full stack developer", quote: "" });
  });

  test(`a subject that is planned goes to the progress screen, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, "/new");
    await find(page);
    await page.getByRole("radio", { name: "Only some subjects" }).check();
    await card(page, "Alphy").getByRole("checkbox").check();
    await card(page, "Alphy").getByRole("radio", { name: "Use the prepared subject Zeta Alpha" }).check();
    await expect(page.getByTestId("build-line")).toContainText("Prepared, so it is ready at once.");
    await card(page, "Alphy").getByRole("radio", { name: "Plan it separately" }).check();
    await page.getByRole("button", { name: "Build Alphy" }).click();
    await page.waitForURL(`**/new?job=job-1&roadmap=${ids.roadmap}`);
    await expect(page.getByRole("heading", { name: "Building your roadmap" })).toBeVisible();
    expect(server.posts.find((p) => p.path === "/subjects/build")!.body).toMatchObject({ build: "Alphy", use_core: null });
  });

  test(`the built roadmap says what is prepared, changed and still to come, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/r/${ids.roadmap}`);
    const notes = page.getByTestId("plan-notes");
    await expect(notes).toContainText("Zeta Alpha · version 2 · 27 Dec 2026", { timeout: 20000 });
    await expect(notes).toContainText("Still to come, one subject at a time: Python.");
    await expect(notes).toContainText("For your job and projects: 1 topic moved earlier, 1 topic added.");
    await page.getByRole("tab", { name: "Path" }).click();
    const list = page.getByRole("tabpanel");
    await expect(list.getByText("Raised for you: “REST APIs in Python”")).toBeVisible();
    await expect(list.getByText("You said you know this")).toBeVisible();
    await expect(list.getByText("Added for you: “relational databases”")).toBeVisible();
    await expect(page.getByRole("group", { name: "Prepare module: For your job and projects" })).toBeVisible();
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-4-roadmap-path`, false);
    await notes.getByText("Which topics, and why").click();
    await shot(page, `${size}-5-roadmap-why`, false);
    await page.getByRole("tab", { name: "Graph" }).click();
    await page.waitForTimeout(800);
    expect(server.errors).toEqual([]);
  });

  test(`a personal part that failed can be tried again, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/r/${ids.roadmap}`, { plan: fixture.plan_failed, job: { kind: "build_stages", status: "failed" } });
    const notes = page.getByTestId("plan-notes");
    await expect(notes).toContainText("Personal part not added yet. The roadmap works without it.", { timeout: 20000 });
    await expect(page.getByText("The job stopped.")).toHaveCount(0);                  // said once, not twice
    await shot(page, `${size}-6-personal-failed`, false);
    await notes.getByRole("button", { name: "Try again" }).click();
    await expect(notes).toContainText("1 topic added.");
    expect(server.posts).toMatchObject([{ path: `/subjects/plans/${ids.roadmap}/personal`, key: KEY }]);
  });
}

test("an empty form asks nothing of the server", async ({ page }) => {
  const server = await open(page, SIZES.laptop, "/new");
  await page.getByRole("button", { name: "Find my subjects" }).click({ timeout: 20000 });
  await expect(page.getByRole("alert").filter({ hasText: "Tell us something first" })).toBeVisible();
  expect(server.posts).toEqual([]);
});

test("with the switch off, the old form is shown", async ({ page }) => {
  const server = await open(page, SIZES.laptop, "/new", { on: false });
  await expect(page.getByLabel("What do you want to learn?")).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole("button", { name: "Find my subjects" })).toHaveCount(0);
  expect(server.errors).toEqual([]);
});

test("hostile text is shown as text, and no subject found says so", async ({ page }) => {
  const hostile = structuredClone(fixture.found);
  hostile.subjects = [{ ...hostile.subjects[1]!, quote: "<img src=x onerror=alert(1)> REST" }];
  const server = await open(page, SIZES.phone, "/new", { found: hostile });
  await find(page);
  await expect(page.getByText("<img src=x onerror=alert(1)> REST")).toBeVisible();
  expect(await noSideScroll(page)).toBe(true);
  server.found = { ...hostile, subjects: [] };
  await page.getByRole("button", { name: "Back to the form" }).click();
  await page.getByRole("button", { name: "Find my subjects" }).click();
  await expect(page.getByText("We found no subject in what you wrote.")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Build/ })).toHaveCount(0);
  await expect(page.getByLabel("Add a subject")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Back to the form" })).toBeVisible();
  expect(server.errors).toEqual([]);
});
