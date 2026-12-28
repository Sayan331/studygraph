/**
 * 18-subjects.spec.ts - the subject form and a roadmap of several subjects, on a laptop and a phone: the form, the subjects with their reasons,
 * the choice, the build (running, stopped, paused at a limit, continued), a subject's notes on first opening, "Prepare this module", and what a
 * built roadmap says about itself. Also: the switch off, an empty form, and hostile text shown as text.
 * The whole API is mocked. The form and plan answers are tests/fixtures/subjects.json, which a backend test proves is what the server answers
 * for a made-up form (backend/tests/test_subject_screen_fixture.py). The stage answers below are typed with the screens' own types.
 * Pictures go to SUBJECT_SHOTS (default test-output/subjects/).
 */
import { expect, test, type Page } from "@playwright/test";
import { signedIn } from "./auth";
import fixture from "../fixtures/subjects.json";
import type { CuratedOverview, StageView } from "../../lib/curated";
import type { SubjectPlan } from "../../lib/subjects";

const DIR = process.env.SUBJECT_SHOTS ?? "../test-output/subjects";
const SIZES = { laptop: { width: 1366, height: 768 }, phone: { width: 390, height: 844 } };
const KEY = "AIza-test-key-not-real";
const { ids } = fixture;
const R = ids.roadmap;
const plans = {
  queued: fixture.plan_queued as unknown as SubjectPlan, paused: fixture.plan_paused as unknown as SubjectPlan,
  done: fixture.plan as unknown as SubjectPlan, failed: fixture.plan_failed as unknown as SubjectPlan,
};
const oneSubject = (plan: SubjectPlan): SubjectPlan => ({ ...plan, subjects: plan.subjects.slice(0, 1) });

// ---------------------------------------------------------------- the made-up stages

type Topic = { id: string; slug: string; title: string; module: string; must: boolean; built: boolean };
const MODULES = {
  "ztest-alpha": [{ id: "m-first", title: "First" }, { id: "m-you", title: "For your job and projects" }],
  python: [{ id: "m-python", title: "Python basics" }],
  databases: [{ id: "m-data", title: "Tables and keys" }],
} as const;
const TITLES: Record<string, string> = { "ztest-alpha": "Zeta Alpha", python: "Python", databases: "Databases" };
const TOPICS: Record<string, Topic[]> = {
  "ztest-alpha": [
    { id: "c-quorble", slug: "ztest-alpha.one", title: "Quorble", module: "m-first", must: false, built: true },
    { id: ids.raised, slug: "ztest-alpha.two", title: "Flimmet", module: "m-first", must: true, built: true },
    { id: ids.extra, slug: "ztest-alpha.you-1", title: "Connection pooling", module: "m-you", must: true, built: false },
  ],
  python: [
    { id: "c-decorators", slug: "python.decorators", title: "Decorators", module: "m-python", must: true, built: false },
    { id: "c-generators", slug: "python.generators", title: "Generators", module: "m-python", must: true, built: false },
  ],
  databases: [{ id: "c-indexing", slug: "databases.indexing", title: "Indexing", module: "m-data", must: true, built: false }],
};
const NONE = { video_minutes: 0, practice_minutes: 0, articles: 0 };
const PROGRESS = { done: 0, total: 6, percent: 0, done_concept_ids: [] as string[] };

type Server = {
  posts: { path: string; body: any; key: string | undefined }[]; errors: string[]; found: typeof fixture.found; on: boolean;
  plan: SubjectPlan; unwritten: Record<string, number>; notesError: Record<string, string>; practice: boolean;
};

const planned = (s: Server) => s.plan.subjects.filter((x) => x.state !== "not_chosen");
const written = (s: Server, stage: string) => !s.unwritten[stage];
const concept = (s: Server, stage: string, t: Topic) => ({
  id: t.id, slug: t.slug, title: t.title, module_id: t.module, level: "core" as const, description: written(s, stage) ? `What ${t.title} is.` : "",
  why_it_matters: written(s, stage) ? "It comes up in interviews." : "", relates_to_summary: "", key_terms: [], interview_questions: [],
  est_minutes: 30, market_weight: 0.5,
});
const step = (position: number, t: Topic) => ({
  position, concept_id: t.id, concept_slug: t.slug, concept_title: t.title, module_id: t.module, level: "core", est_minutes: 30, gap: t.built,
  built: t.built, done: false, why_next: "", watch_minutes: 0, study_minutes: 30, time_is_estimate: !t.built,
  time_label: t.built ? "10 min" : "about 30 min (estimate)", time_note: "", segments: [], videos: {},
  fallback: t.built ? [{ kind: "note" as const, title: "In short", url: "", domain: "", section: "", summary: `A short note on ${t.title}.`, source: "prepared" }] : [],
});

function overview(s: Server): CuratedOverview {
  const stages = planned(s).map((subject) => {
    const ready = subject.state === "ready";
    const modules = ready ? MODULES[subject.stage as keyof typeof MODULES].map((m, i) => {
      const own = TOPICS[subject.stage]!.filter((t) => t.module === m.id);
      return { id: m.id, title: m.title, position: i + 1, concept_ids: own.map((t) => t.id), interview_ids: own.filter((t) => t.must).map((t) => t.id) };
    }) : [];
    return { id: subject.stage, title: TITLES[subject.stage]!, state: subject.state as "ready", unwritten: s.unwritten[subject.stage] ?? 0,
      notes_error: s.notesError[subject.stage] ?? "", modules, outcome: "", author_hours: null, project: null, time: NONE, interview_time: NONE };
  });
  return { id: R, title: "Zeta Alpha, Python, Databases", topics: ["Alpha"], is_sample: false, built: true, stages, links: [], sources: [],
    sources_note: "", author_hours: null, time: NONE, interview_time: NONE, progress: PROGRESS };
}

function stageView(s: Server, stage: string): StageView {
  const own = TOPICS[stage]!;
  const modules = MODULES[stage as keyof typeof MODULES].map((m, i) => ({ id: m.id, title: m.title, position: i + 1 }));
  return {
    stage_id: stage, title: TITLES[stage]!, outside: [], steps: own.map((t, i) => step(i + 1, t)),
    extras: Object.fromEntries(own.map((t) => [t.slug, { priority: t.must ? "must" as const : "good" as const, interview_first: t.must, practice: [] }])),
    roadmap: { id: R, title: "Zeta Alpha, Python, Databases", topics: ["Alpha"], status: "ready", learner_profile: null, latest_job: null, is_sample: false,
      modules, concepts: own.map((t) => concept(s, stage, t)), edges: [], study_order: own.map((t) => t.slug), progress: PROGRESS },
  };
}

/** Practice of one prepared topic, as the roadmap of a single prepared subject carries it. The second address is hostile on purpose. */
const PRACTICE = [
  { type: "exercise" as const, title: "Sort four snippets", instructions: "<img src=x onerror=alert(1)> List the terms.", minutes: 15, url: "https://example.org/sheet" },
  { type: "quick_check" as const, title: "Say it aloud", instructions: "Explain it in one minute.", minutes: 5, url: "javascript:alert(1)" },
];

/** The whole roadmap as GET /roadmaps/{id} gives it: the single-subject screen and the "Prepare" card read it. */
function whole(s: Server) {
  const ready = planned(s).filter((x) => x.state === "ready");
  const topics = ready.flatMap((x) => TOPICS[x.stage]!.map((t) => ({ stage: x.stage, t })));
  return {
    id: R, title: "Zeta Alpha", topics: ["Alpha"], status: "ready", learner_profile: null, is_sample: false, latest_job: null,
    modules: ready.flatMap((x) => MODULES[x.stage as keyof typeof MODULES].map((m, i) => ({ id: m.id, title: m.title, position: i + 1 }))),
    concepts: topics.map(({ stage, t }) => ({ ...concept(s, stage, t), practice: s.practice && t.id === "c-quorble" ? PRACTICE : [] })),
    edges: [], study_order: topics.map(({ t }) => t.slug),
  };
}

type Options = Partial<Pick<Server, "found" | "plan" | "on" | "unwritten" | "notesError" | "practice">> & { key?: boolean };

async function open(page: Page, viewport: { width: number; height: number }, path: string, options: Options = {}): Promise<Server> {
  const server: Server = { posts: [], errors: [], found: options.found ?? fixture.found, plan: options.plan ?? plans.done, on: options.on ?? true,
    unwritten: { ...options.unwritten }, notesError: { ...options.notesError }, practice: options.practice ?? false };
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
      const body = request.postDataJSON() as { scope: string; subjects: { ticked: boolean }[] };
      const stages = body.scope === "complete" ? body.subjects.length : body.subjects.filter((x) => x.ticked).length;
      return route.fulfill({ status: 202, json: { roadmap_id: R, job_id: "job-1", stages } });
    }
    if (p === `/subjects/plans/${R}`) return route.fulfill({ json: { plan: server.plan } });
    if (p === `/subjects/plans/${R}/continue`) {
      server.plan = plans.done;
      return route.fulfill({ status: 202, json: { roadmap_id: R, job_id: "job-2", stages: 3 } });
    }
    if (p === `/subjects/plans/${R}/stop`) {
      server.plan = plans.paused;
      return route.fulfill({ json: { roadmap_id: R, job_id: null, stages: 3 } });
    }
    const notes = p.match(new RegExp(`^/subjects/plans/${R}/stages/([^/]+)/notes$`));
    if (notes) {
      server.plan = { ...server.plan, writing: { [notes[1]!]: "job-3" } };
      return route.fulfill({ status: 202, json: { roadmap_id: R, job_id: "job-3", stages: 1 } });
    }
    if (p === `/roadmaps/${R}/stages`) return route.fulfill({ json: overview(server) });
    const one = p.match(new RegExp(`^/roadmaps/${R}/stages/([^/]+)$`));
    if (one) return route.fulfill({ json: stageView(server, one[1]!) });
    if (p === `/roadmaps/${R}`) return route.fulfill({ json: whole(server) });
    if (p === `/roadmaps/${R}/path`) return route.fulfill({ json: { roadmap_id: R, steps: whole(server).concepts.length ? planned(server).filter((x) => x.state === "ready").flatMap((x) => TOPICS[x.stage]!.map((t, i) => step(i + 1, t))) : [] } });
    if (p === `/roadmaps/${R}/prepare_estimate`) return route.fulfill({ json: { steps: 1, already_prepared: false, max_credits: 1, roadmap_credits_left: 12, roadmap_credit_cap: 12, cycle_credits_left: 40 } });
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
  test(`form, subjects, choice and a build of several, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, "/new", { plan: plans.queued });
    await expect(page.getByRole("button", { name: "Find my subjects" })).toBeVisible({ timeout: 20000 });
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-01-form`);
    await find(page);
    expect(server.posts[0]).toMatchObject({ path: "/subjects/find", key: KEY, body: { form: { wanted: ["Databases"], in_words: "my Python is basic", weekly_hours: 10, deadline: null } } });

    await expect(card(page, "Python")).toContainText("From the job description: “REST APIs in Python”");
    await expect(card(page, "Databases")).toContainText("You asked for it");
    await expect(card(page, "Alpha")).toContainText("Prepared");
    await expect(card(page, "Alpha")).toContainText("version 2 · 27 Dec 2026");
    await expect(card(page, "Alphy")).toContainText("Is it the one you mean?");
    await expect(card(page, "Alphy").getByRole("radio", { name: "Plan it separately" })).toBeChecked();
    await expect(page.getByRole("combobox", { name: "Your level in Python" })).toHaveValue("beginner");
    await expect(page.getByText("Each subject becomes a stage of one roadmap.")).toBeVisible();
    await expect(card(page, "System Design")).toContainText("Usual for: backend engineer");
    await expect(page.getByText("Contact details and links were removed")).toBeVisible();
    await expect(page.getByText("left out")).toHaveCount(0);
    // first a plain list with levels and the question: no tick box and no "Add a subject" yet
    await expect(page.getByRole("checkbox")).toHaveCount(0);
    await expect(page.getByLabel("Add a subject")).toHaveCount(0);
    await shot(page, `${size}-02-subjects`);
    // nothing is chosen for the learner: no build until the question is answered and a subject ticked
    await expect(page.getByRole("button", { name: "Build my roadmap" })).toBeDisabled();
    await page.getByRole("radio", { name: "Complete roadmap" }).check();
    await expect(page.getByTestId("build-line")).toContainText("6 subjects, each a stage of one roadmap. 1 prepared and ready at once.");
    await expect(page.getByRole("button", { name: "Build my roadmap" })).toBeEnabled();
    await expect(page.getByRole("checkbox")).toHaveCount(0);
    await page.getByRole("radio", { name: "Only some subjects" }).check();
    await expect(page.getByRole("checkbox")).toHaveCount(6);
    await expect(page.getByText("Tick the subjects you want.")).toBeVisible();
    await card(page, "Python").getByRole("checkbox").check();
    await expect(page.getByTestId("build-line")).toContainText("1 subject. About 10 model calls, 1 on the slower model.");
    await card(page, "Alpha").getByRole("checkbox").check();
    await page.getByLabel("Add a subject").fill("python");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(page.getByText("Already on the list as Python.")).toBeVisible();
    await page.getByLabel("Add a subject").fill("Git");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(card(page, "Git")).toContainText("You added it");
    await expect(card(page, "Git").getByRole("checkbox")).toBeChecked();
    await expect(page.getByTestId("build-line")).toContainText("3 subjects, each a stage of one roadmap.");
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-03-choice`);

    await page.reload();                                                           // nothing is asked of the model again
    await expect(page.getByRole("button", { name: "Build my roadmap" })).toBeVisible({ timeout: 20000 });
    expect(server.posts.filter((p) => p.path === "/subjects/find")).toHaveLength(1);
    await page.getByRole("button", { name: "Build my roadmap" }).click();
    await page.waitForURL(`**/c/${R}`);
    const sent = server.posts.find((p) => p.path === "/subjects/build")!.body;
    expect(sent.scope).toBe("some");
    expect(sent.subjects.filter((x: { ticked: boolean }) => x.ticked).map((x: { name: string }) => x.name)).toEqual(["Python", "Alpha", "Git"]);
    expect(server.errors).toEqual([]);
  });

  test(`one subject of a role goes to the roadmap page, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, "/new", { found: fixture.found_role, plan: oneSubject(plans.queued) });
    await page.getByLabel("In your own words").fill("I want a full stack developer job", { timeout: 20000 });
    await page.getByRole("button", { name: "Find my subjects" }).click();
    await expect(card(page, "JavaScript")).toContainText("Usual for: full stack developer");
    await expect(page.getByText("Usual for: full stack developer")).toHaveCount(6);
    await expect(page.getByRole("checkbox")).toHaveCount(0);
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-04-role-only`);
    await page.getByRole("radio", { name: "Only some subjects" }).check();
    await card(page, "JavaScript").getByRole("checkbox").check();
    await page.getByRole("button", { name: "Build JavaScript" }).click();
    await page.waitForURL(`**/r/${R}`);
    const sent = server.posts.find((p) => p.path === "/subjects/build")!.body;
    expect(sent.subjects[0]).toMatchObject({ name: "JavaScript", reason_from: "usual", usual_for: "full stack developer", quote: "" });
  });

  test(`a build in progress shows what is ready and can be stopped, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/c/${R}?view=path`, { plan: plans.queued });
    const notes = page.getByTestId("plan-notes");
    await expect(notes).toContainText("1 of 3 subjects ready.", { timeout: 20000 });
    await expect(page.getByRole("tabpanel")).toContainText("Waiting to be planned");
    await expect(notes).toContainText("Zeta Alpha · version 2 · 27 Dec 2026");
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-05-building`, false);
    await notes.getByRole("button", { name: "Stop" }).click();
    await expect(notes).toContainText("2 of 3 subjects ready.");
    await expect(notes.getByRole("button", { name: "Continue" })).toBeVisible();
    expect(server.posts.map((p) => p.path)).toEqual([`/subjects/plans/${R}/stop`]);
    expect(server.errors).toEqual([]);
  });

  test(`paused at the stronger model's limit, it can go on with the light one, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/c/${R}?view=path`, { plan: plans.paused });
    const notes = page.getByTestId("plan-notes");
    await expect(notes).toContainText("The stronger model's daily limit is used up.", { timeout: 20000 });
    await expect(page.getByRole("tabpanel")).toContainText("Paused");
    await expect(notes).not.toContainText("Adding the part for your job");
    await shot(page, `${size}-06-paused`, false);
    await page.getByRole("button", { name: /Databases/ }).first().click();
    await expect(page.getByTestId("stage-note")).toContainText("Paused.");
    await expect(page.getByText("This subject has no topics yet.")).toBeVisible();
    await shot(page, `${size}-07-paused-subject`, false);
    await page.getByRole("button", { name: "All subjects" }).click();
    await notes.getByRole("button", { name: "Go on with the light model" }).click();
    await expect(notes).toContainText("For your job and projects");
    expect(server.posts).toMatchObject([{ path: `/subjects/plans/${R}/continue`, body: { light: true }, key: KEY }]);
    expect(server.errors).toEqual([]);
  });

  test(`a subject's notes are written when it is first opened, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/c/${R}?view=path`, { unwritten: { python: 2 } });
    await expect(page.getByTestId("plan-notes")).toContainText("Planned: about", { timeout: 20000 });
    expect(server.posts).toEqual([]);                                              // nothing is written for a subject never opened
    await shot(page, `${size}-08-all-ready`, false);
    await page.getByRole("button", { name: /Python/ }).first().click();
    const note = page.getByTestId("stage-note");
    await expect(note).toContainText("Writing the notes of this subject.");
    await shot(page, `${size}-09-writing-notes`, false);
    server.unwritten = {};
    server.plan = plans.done;
    await expect(note).not.toContainText("Writing the notes", { timeout: 15000 });
    expect(server.posts.map((p) => p.path)).toEqual([`/subjects/plans/${R}/stages/python/notes`]);
    expect(server.errors).toEqual([]);
  });

  test(`notes that failed wait for the button, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/c/${R}?stage=python&view=path`, { unwritten: { python: 2 }, notesError: { python: "The model is busy." } });
    const note = page.getByTestId("stage-note");
    await expect(note).toContainText("2 topics have no notes yet. The model is busy.", { timeout: 20000 });
    await page.waitForTimeout(800);
    expect(server.posts).toEqual([]);
    await note.getByRole("button", { name: "Write the notes" }).click();
    await expect(note).toContainText("Writing the notes of this subject.");
    expect(server.posts).toMatchObject([{ path: `/subjects/plans/${R}/stages/python/notes`, key: KEY }]);
  });

  test(`a module's topics, why they are there, and preparing its videos, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/c/${R}?stage=ztest-alpha&module=m-first&view=path`);
    const list = page.getByRole("tabpanel");
    await expect(list.getByRole("heading", { name: "Flimmet" })).toBeVisible({ timeout: 20000 });
    await expect(list.getByRole("heading", { name: "Quorble" })).toHaveCount(0);      // must-know first, until the full roadmap is chosen
    await page.getByRole("button", { name: /^Full roadmap/ }).click();
    await expect(list.getByRole("heading", { name: "Quorble" })).toBeVisible();
    await shot(page, `${size}-10-module-path`, false);
    await page.goto(`/c/${R}?stage=ztest-alpha&module=m-you&view=path`);
    const prepare = page.getByRole("group", { name: "Prepare module: For your job and projects" });
    await expect(prepare).toBeVisible({ timeout: 20000 });
    await prepare.getByRole("button", { name: "Prepare this module" }).click();
    await expect(prepare).toContainText("up to 1 transcript credit");
    await shot(page, `${size}-11-module-prepare`, false);
    await page.getByRole("tab", { name: "Graph" }).click();
    await page.getByRole("button", { name: "Prepare this module" }).first().click();
    await expect(page.getByRole("complementary", { name: "Module: For your job and projects" })).toBeVisible();
    await shot(page, `${size}-12-module-graph`, false);
    expect(await noSideScroll(page)).toBe(true);
    expect(server.errors).toEqual([]);
  });

  test(`what was left out is said at the subject, ${size}`, async ({ page }) => {
    await open(page, viewport, `/c/${R}?stage=databases&view=path`);
    const note = page.getByTestId("stage-note");
    await note.getByText("taught in an earlier subject").click({ timeout: 20000 });
    await expect(note).toContainText("Connectionpools: see Connectionpools in Python");
    await shot(page, `${size}-13-shared`, false);
  });

  test(`a single subject being built, then its personal part failing, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/r/${R}`, { plan: { ...oneSubject(plans.failed) } });
    const notes = page.getByTestId("plan-notes");
    await expect(notes).toContainText("Personal part not added yet. The roadmap works without it.", { timeout: 20000 });
    await shot(page, `${size}-14-personal-failed`, false);
    await notes.getByText("Which topics, and why").click();
    await shot(page, `${size}-15-why`, false);
    server.plan = oneSubject(plans.done);
    await notes.getByRole("button", { name: "Continue" }).click();
    await expect.poll(() => server.posts.map((p) => p.path)).toEqual([`/subjects/plans/${R}/continue`]);
    expect(server.errors).toEqual([]);
  });

  test(`a single prepared subject shows its practice on the roadmap page, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/r/${R}`, { plan: oneSubject(plans.done), practice: true });
    await page.getByRole("tab", { name: "Path" }).click({ timeout: 20000 });
    const list = page.getByRole("tabpanel");
    await expect(list.getByText("Practice (2)")).toHaveCount(1);                    // only the topic that has some
    await list.getByText("Practice (2)").click();
    await expect(list.getByText("<img src=x onerror=alert(1)> List the terms.")).toBeVisible();
    await expect(list.getByRole("link", { name: "Open the page" })).toHaveCount(1);  // the javascript: address is not a link
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-16-practice-path`, false);
    await list.getByRole("button", { name: "Show Quorble in the graph" }).click();
    const panel = page.getByRole("complementary", { name: "Details: Quorble" });
    if (size === "phone") await panel.getByRole("button", { name: "Show more" }).click();   // the phone sheet opens small
    await expect(panel.getByRole("heading", { name: "Practice" })).toBeVisible();
    await expect(panel.getByRole("link", { name: "Open the page" })).toHaveCount(1);
    await shot(page, `${size}-17-practice-graph`, false);
    expect(server.errors).toEqual([]);
  });

  test(`a roadmap of several subjects opens on its stages, ${size}`, async ({ page }) => {
    await open(page, viewport, `/r/${R}`);
    await page.waitForURL(`**/c/${R}`, { timeout: 20000 });
    await expect(page.getByTestId("plan-notes")).toBeVisible();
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
  server.found = { ...hostile, subjects: [], nothing_found: true };
  await page.getByRole("button", { name: "Back to the form" }).click();
  await page.getByRole("button", { name: "Find my subjects" }).click();
  await expect(page.getByText("We found no subject in what you wrote.")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Build/ })).toHaveCount(0);
  await expect(page.getByLabel("Add a subject")).toBeVisible();                      // they add by hand

  await page.getByLabel("Add a subject").fill("System Design");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.getByRole("button", { name: /^Build/ })).toBeVisible();          // added by hand: it can be built
  await expect(page.getByRole("checkbox").first()).toBeChecked();
  await expect(page.getByRole("button", { name: "Back to the form" })).toBeVisible();
  expect(server.errors).toEqual([]);
});
