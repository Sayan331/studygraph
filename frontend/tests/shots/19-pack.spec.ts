/**
 * 19-pack.spec.ts - the prompt pack, on a laptop and a phone: choosing who writes the notes, the stage screens of such a subject, the parts and
 * their prompts, pasting and uploading an answer, what went in and what did not, and reading a topic afterwards. Also: hostile text shown as
 * text, and a roadmap deleted while the answer was being checked.
 * The whole API is mocked. The parts, the prompt, the answer's result and the plan are tests/fixtures/pack.json, which a backend test proves is
 * what the server answers (backend/tests/test_pack_screen_fixture.py); the subject form's answers are tests/fixtures/subjects.json.
 * Pictures go to PACK_SHOTS (default test-output/pack/).
 */
import { expect, test, type Page } from "@playwright/test";
import { signedIn } from "./auth";
import form from "../fixtures/subjects.json";
import fixture from "../fixtures/pack.json";
import type { CuratedOverview, StageView } from "../../lib/curated";
import type { PackResult, PackView } from "../../lib/pack";
import type { PathStep } from "../../lib/schemas";
import type { SubjectPlan } from "../../lib/subjects";

const DIR = process.env.PACK_SHOTS ?? "../test-output/pack";
const SIZES = { laptop: { width: 1366, height: 768 }, phone: { width: 390, height: 844 } };
const KEY = "AIza-test-key-not-real";
const R = fixture.ids.roadmap;
const before = fixture.view as unknown as PackView;
const after = fixture.after as unknown as PackView;
const result = fixture.result as unknown as PackResult;
const plan = fixture.plan as unknown as SubjectPlan;
const ANSWER = 'Here you go!\n```json\n{"format": "studygraph-pack-v1", "topics": []}\n```';
const VIDEO = "abcdefghijk";

const python = before.stages[0]!;
const topics = python.parts[0]!.topics;                              // the eight topics of part 1: one module of the made-up stage
const written = new Set(result.added.map((t) => t.id));
const NONE = { video_minutes: 0, practice_minutes: 0, articles: 0 };
const PROGRESS = { done: 0, total: topics.length, percent: 0, done_concept_ids: [] as string[] };
const PRACTICE = [{ type: "exercise" as const, title: "Time a function", instructions: "Write a decorator that prints how long a call took.", minutes: 30, expected_result: "The time is printed after each call.", hint: "Use time.perf_counter." }];

const NOTES: Record<string, string> = {
  Decorators: "A decorator wraps a function to add behaviour without changing its code.",
  Generators: "A generator hands out one value at a time and remembers where it stopped.",
};
const concept = (t: (typeof topics)[number], done: boolean) => ({
  id: t.id, slug: t.id, title: t.title, module_id: "m-python", level: "core" as const,
  description: done ? NOTES[t.title] ?? `What ${t.title} is.` : "",
  why_it_matters: done ? "Interviewers ask how they work and where you have used them." : "", relates_to_summary: "", key_terms: [],
  interview_questions: done ? [{ question: "What does the @ line do?", strong_answer_includes: ["it replaces the function with the wrapper's result"], follow_ups: [] }] : [],
  est_minutes: 30, market_weight: 0.5,
});
const step = (position: number, t: (typeof topics)[number], done: boolean): PathStep => ({
  position, concept_id: t.id, concept_slug: t.id, concept_title: t.title, module_id: "m-python", level: "core", est_minutes: 30, gap: false,
  built: done, done: false, why_next: "", watch_minutes: done ? 10 : 0, study_minutes: 30, time_is_estimate: !done,
  time_label: done ? "25 min" : "about 30 min (estimate)", time_note: "",
  segments: done ? [{ youtube_id: VIDEO, start_s: 0, end_s: 600, summary: "The idea, with examples.", whole: true, role: "primary", ref: `${VIDEO}:0-600` }] : [],
  videos: done ? { [VIDEO]: { youtube_id: VIDEO, title: "Decorators explained", channel_title: "A real channel", duration_s: 600 } } : {},
  fallback: done ? [{ kind: "article" as const, title: "Decorators - Python documentation", url: "https://docs.python.org/3/glossary.html", domain: "docs.python.org", section: "", summary: "The definition, in two paragraphs.", source: "chat" }] : [],
});

type Server = { posts: { path: string; body: string; type: string | undefined; key: string | undefined }[]; errors: string[]; plan: SubjectPlan; answered: boolean; result: PackResult; refuse: { status: number; detail: string } | null };
type Options = Partial<Pick<Server, "plan" | "answered" | "result" | "refuse">>;

function overview(s: Server): CuratedOverview {
  const stages = s.plan.subjects.filter((x) => x.state !== "not_chosen").map((x) => {
    const mine = x.stage === "python";
    return { id: x.stage, title: x.title, state: "ready" as const, unwritten: x.prepared ? 0 : mine && s.answered ? 26 - written.size : 26, notes_error: "",
      modules: mine ? [{ id: "m-python", title: "Functions and more", position: 1, concept_ids: topics.map((t) => t.id), interview_ids: topics.map((t) => t.id) }] : [],
      outcome: "", author_hours: null, project: null, time: NONE, interview_time: NONE };
  });
  return { id: R, title: "Zeta Alpha, Python, Databases", topics: ["Python"], is_sample: false, built: true, stages, links: [], sources: [],
    sources_note: "", author_hours: null, time: NONE, interview_time: NONE, progress: PROGRESS };
}

function roadmap(s: Server) {
  return { id: R, title: "Python", topics: ["Python"], status: "ready", learner_profile: null, latest_job: null, is_sample: false,
    modules: [{ id: "m-python", title: "Functions and more", position: 1 }], concepts: topics.map((t) => concept(t, s.answered && written.has(t.id))),
    edges: [], study_order: topics.map((t) => t.id), progress: PROGRESS };
}

const steps = (s: Server) => topics.map((t, i) => step(i + 1, t, s.answered && written.has(t.id)));

function stageView(s: Server): StageView {
  return {
    stage_id: "python", title: "Python", outside: [], steps: steps(s), roadmap: roadmap(s),
    extras: Object.fromEntries(topics.map((t) => [t.id, { priority: "must" as const, interview_first: true, practice: s.answered && written.has(t.id) ? PRACTICE : [] }])),
  };
}

async function open(page: Page, viewport: { width: number; height: number }, path: string, options: Options = {}): Promise<Server> {
  const server: Server = { posts: [], errors: [], plan: options.plan ?? plan, answered: options.answered ?? false, result: options.result ?? result, refuse: options.refuse ?? null };
  page.on("pageerror", (e) => server.errors.push(e.message));
  page.on("dialog", (d) => { server.errors.push(`a script ran: ${d.message()}`); void d.dismiss(); });
  await signedIn(page);
  await page.addInitScript((key) => localStorage.setItem("studygraph.settings.v1", JSON.stringify({ state: { provider: "gemini", keys: { gemini: key }, choices: {} }, version: 0 })), KEY);
  await page.route((url) => url.port === "8000", (route) => {
    const request = route.request();
    const p = new URL(request.url()).pathname;
    if (request.method() === "POST") server.posts.push({ path: p, body: request.postData() ?? "", type: request.headers()["content-type"], key: request.headers()["x-llm-key"] });
    if (p === "/health") return route.fulfill({ json: { status: "ok", projects: false, subjects: true } });
    if (p === "/me") return route.fulfill({ json: { email: "ada@example.com", email_verified: true, invited: true } });
    if (p === "/roadmaps") return route.fulfill({ json: { roadmaps: [] } });
    if (p === "/subjects/find") return route.fulfill({ json: form.found });
    if (p === "/subjects/build") return route.fulfill({ status: 202, json: { roadmap_id: R, job_id: "job-1", stages: 2 } });
    if (p === `/subjects/plans/${R}`) return route.fulfill({ json: { plan: server.plan } });
    if (p === `/subjects/plans/${R}/pack`) return route.fulfill({ json: server.answered ? after : before });
    if (p === `/subjects/plans/${R}/pack/python/1`) {
      if (request.method() === "GET") return route.fulfill({ json: fixture.prompt });
      if (server.refuse) return route.fulfill({ status: server.refuse.status, json: { detail: server.refuse.detail } });
      server.answered = server.result.added.length > 0;
      return route.fulfill({ json: server.result });
    }
    if (p === `/roadmaps/${R}/stages`) return route.fulfill({ json: overview(server) });
    if (p === `/roadmaps/${R}/stages/python`) return route.fulfill({ json: stageView(server) });
    if (p === `/roadmaps/${R}`) return route.fulfill({ json: roadmap(server) });
    if (p === `/roadmaps/${R}/path`) return route.fulfill({ json: { roadmap_id: R, steps: steps(server) } });
    return route.abort();
  });
  await page.setViewportSize(viewport);
  await page.goto(path);
  return server;
}

const noSideScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const shot = async (page: Page, name: string, fullPage = true) => { await page.waitForTimeout(400); await page.screenshot({ path: `${DIR}/${name}.png`, fullPage }); };
const firstPart = (page: Page) => page.getByRole("region", { name: "Python" }).getByTestId("pack-part").first();

for (const [size, viewport] of Object.entries(SIZES)) {
  test(`the learner says who writes the notes, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, "/new");
    await page.getByLabel("In your own words").fill("my Python is basic", { timeout: 20000 });
    await page.getByRole("button", { name: "Find my subjects" }).click();
    await page.getByRole("radio", { name: "Only some subjects" }).check();
    const card = (name: string) => page.getByRole("listitem").filter({ has: page.getByRole("combobox", { name: `Your level in ${name}` }) });
    const who = page.getByRole("group", { name: "Who writes the notes and finds the videos?" });
    await card("Alpha").getByRole("checkbox").check();
    await expect(page.getByRole("button", { name: "Build Alpha" })).toBeEnabled();
    await expect(who).toHaveCount(0);                                    // a prepared subject needs no writer
    await card("Python").getByRole("checkbox").check();
    await expect(who.getByRole("radio", { name: "StudyGraph, with your API key" })).toBeChecked();
    await who.getByRole("radio", { name: "Your own ChatGPT or Claude chat" }).check();
    await expect(who).toContainText("at most 8 topics at a time");
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-01-who-writes`);
    await page.getByRole("button", { name: "Build my roadmap" }).click();
    await page.waitForURL(`**/c/${R}`);
    expect(JSON.parse(server.posts.find((p) => p.path === "/subjects/build")!.body).writer).toBe("chat");
    expect(server.errors).toEqual([]);
  });

  test(`a subject for the chat offers the pack and nothing that needs a job, ${size}`, async ({ page }) => {
    const server = await open(page, viewport, `/c/${R}?view=path`);
    await expect(page.getByTestId("plan-notes")).toContainText("Your own chat writes the notes, part by part.", { timeout: 20000 });
    await shot(page, `${size}-02-subjects`, false);
    await page.goto(`/c/${R}?stage=python&module=m-python&view=path`);
    const note = page.getByTestId("stage-note");
    await expect(note).toContainText("Your own chat writes this subject's notes: 26 topics have none yet.", { timeout: 20000 });
    await expect(page.getByRole("tabpanel").getByRole("heading", { name: "Decorators" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Prepare this module" })).toHaveCount(0);
    await shot(page, `${size}-02b-stage-before`, false);
    await page.getByRole("tab", { name: "Graph" }).click();
    await page.waitForTimeout(600);
    await expect(page.getByRole("button", { name: "Prepare this module" })).toHaveCount(0);
    await note.getByRole("link", { name: "Open the prompt pack" }).click();
    await page.waitForURL(`**/c/${R}/pack`);
    expect(server.posts).toEqual([]);                                     // no notes are asked of a model
    expect(server.errors).toEqual([]);
  });

  test(`a part's prompt is shown and copied, and a pasted answer says what went in, ${size}`, async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    const server = await open(page, viewport, `/c/${R}/pack`);
    await expect(page.getByRole("heading", { name: "Write the notes with your own chat" })).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole("region", { name: "Python" })).toContainText("26 topics in 4 parts. None has notes yet.");
    await expect(page.getByTestId("pack-part")).toHaveCount(8);            // the prepared subject has no parts
    await shot(page, `${size}-03-parts`);
    const part = firstPart(page);
    await part.getByRole("button", { name: /^Part 1/ }).click();
    const prompt = part.getByRole("textbox", { name: "Prompt for part 1" });
    await expect(prompt).toHaveValue(fixture.prompt.prompt);
    await expect(part.getByText("Turn on web search in your chat first, so it can find videos.")).toBeVisible();
    await part.getByRole("button", { name: "Copy prompt" }).click();
    await expect(part.getByText("Copied.")).toBeVisible();
    expect((await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n")).toBe(fixture.prompt.prompt);
    await expect(part.getByRole("button", { name: "Check and add" })).toBeDisabled();
    await shot(page, `${size}-04-prompt`, false);
    await part.getByRole("textbox", { name: "2. Paste your chat's answer" }).fill(ANSWER);
    await part.getByRole("button", { name: "Check and add" }).click();
    const outcome = part.getByTestId("pack-result");
    await expect(outcome).toContainText("2 topics added. 1 topic needs fixing. 1 of those added had a video left out.");
    await expect(outcome.getByRole("heading", { name: "Added, but a video was left out" })).toBeVisible();
    await expect(outcome).toContainText("YouTube has no video with the id zzzzzzzzzzz");
    await expect(outcome).toContainText("it holds HTML");
    await expect(part.getByText("No videos in this part yet")).toHaveCount(0);
    await expect(outcome).toContainText("1 of its ids is not a topic of this roadmap.");
    await expect(outcome.getByRole("textbox", { name: "Paste this back into your chat" })).toHaveValue(result.fix_message);
    await expect(part).toContainText("8 topics · 2 of 8 with notes");
    await expect(page.getByRole("region", { name: "Python" })).toContainText("2 have notes.");
    await outcome.getByRole("button", { name: "Copy the fix-this message" }).click();
    expect((await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n")).toBe(result.fix_message);
    const sent = server.posts.at(-1)!;
    expect([sent.body, sent.type?.split(";")[0], sent.key]).toEqual([ANSWER, "text/plain", undefined]);   // the model key is not sent
    expect(await noSideScroll(page)).toBe(true);
    await outcome.scrollIntoViewIfNeeded();
    await shot(page, `${size}-05-result`);
    expect(server.errors).toEqual([]);
  });

  test(`an answer can be uploaded as a file; a huge one is not read, ${size}`, async ({ page }) => {
    const shared = '"Decorators" and "Generators" use the same whole video.';
    const server = await open(page, viewport, `/c/${R}/pack`, { result: { ...result, shared_videos: [shared] } });
    const part = firstPart(page);
    await part.getByRole("button", { name: /^Part 1/ }).click({ timeout: 20000 });
    const file = part.getByLabel("or upload it as a file");
    await file.setInputFiles({ name: "big.json", mimeType: "application/json", buffer: Buffer.alloc(before.max_upload_bytes + 1, "a") });
    await expect(part.getByText("That file is too large (at most 200 KB).")).toBeVisible();
    await expect(part.getByRole("button", { name: "Check and add" })).toBeDisabled();
    await file.setInputFiles({ name: "answer.json", mimeType: "application/json", buffer: Buffer.from(ANSWER) });
    await expect(part.getByText('Read answer.json. Press "Check and add".')).toBeVisible();
    await expect(part.getByRole("textbox", { name: "2. Paste your chat's answer" })).toHaveValue(ANSWER);
    await shot(page, `${size}-06-uploaded`, false);
    await part.getByRole("button", { name: "Check and add" }).click();
    await expect(part.getByTestId("pack-result")).toContainText("2 topics added.");
    await expect(part.getByTestId("pack-result").getByText(shared)).toBeVisible();
    expect(server.posts.map((p) => p.body)).toEqual([ANSWER]);
    expect(server.errors).toEqual([]);
  });

  test(`a written topic has its note, video, page and practice, ${size}`, async ({ page }) => {
    await open(page, viewport, `/c/${R}?stage=python&module=m-python&view=path`, { answered: true });
    const list = page.getByRole("tabpanel");
    await expect(list.getByRole("link", { name: /Decorators - Python documentation/ }).first()).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId("stage-note")).toContainText("24 topics have none yet");
    await shot(page, `${size}-07-written-path`, false);
    await page.getByRole("tab", { name: "Graph" }).click();
    await page.locator(".react-flow__node").filter({ hasText: "Decorators" }).click();
    const panel = page.getByRole("complementary", { name: /Decorators/ });
    await expect(panel).toContainText("wraps a function to add behaviour");
    if (size === "phone") await panel.getByRole("button", { name: /more|expand/i }).first().click();
    await expect(panel).toContainText("Time a function");
    await expect(panel.getByRole("button", { name: "Find a video for this concept" })).toHaveCount(0);
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-08-written-topic`, false);
  });

  test(`a single subject for the chat opens on the stage screens, ${size}`, async ({ page }) => {
    await open(page, viewport, `/r/${R}`, { plan: { ...plan, subjects: plan.subjects.filter((x) => x.stage === "python") } });
    await page.waitForURL(`**/c/${R}`, { timeout: 20000 });
    await expect(page.getByTestId("plan-notes")).toContainText("Your own chat writes the notes");
  });
}

for (const [size, viewport] of Object.entries(SIZES)) {
  test(`a part with notes and no video at all says so, ${size}`, async ({ page }) => {
    const bare: PackView = { ...after, stages: after.stages.map((s) => ({ ...s, parts: s.parts.map((p) => ({ ...p, topics: p.topics.map((t) => ({ ...t, video: false })) })) })) };
    const server = await open(page, viewport, `/c/${R}/pack`);
    await page.route((url) => url.port === "8000" && url.pathname === `/subjects/plans/${R}/pack`, (route) => route.fulfill({ json: bare }));
    await page.reload();
    await expect(firstPart(page)).toContainText("No videos in this part yet: turn on web search in your chat and send the prompt again.", { timeout: 20000 });
    await expect(page.getByText("No videos in this part yet")).toHaveCount(1);      // parts without notes say nothing
    expect(await noSideScroll(page)).toBe(true);
    await shot(page, `${size}-09-no-videos`, false);
    expect(server.errors).toEqual([]);
  });
}

test("a learner at a daily limit is told so and keeps what was pasted", async ({ page }) => {
  const detail = "You have had 50 answers checked today, which is the daily limit. Nothing was added now, and what you saved before is kept. The limit resets in about 3 hours.";
  const server = await open(page, SIZES.phone, `/c/${R}/pack`, { refuse: { status: 429, detail } });
  const part = firstPart(page);
  await part.getByRole("button", { name: /^Part 1/ }).click({ timeout: 20000 });
  await part.getByRole("textbox", { name: "2. Paste your chat's answer" }).fill(ANSWER);
  await part.getByRole("button", { name: "Check and add" }).click();
  await expect(part.getByRole("alert")).toContainText(detail);
  await expect(part.getByRole("textbox", { name: "2. Paste your chat's answer" })).toHaveValue(ANSWER);
  expect(server.errors).toEqual([]);
});

test("hostile text in a result is shown as text", async ({ page }) => {
  const bad = "<img src=x onerror=alert(1)>";
  const hostile: PackResult = { added: [], videos_left_out: [], shared_videos: [], hints: [], general: [], fix_message: `Fix ${bad}`, problems: [{ id: "python.python-c0", title: bad, messages: [`${bad} is not allowed`] }] };
  const server = await open(page, SIZES.phone, `/c/${R}/pack`, { result: hostile });
  const part = firstPart(page);
  await part.getByRole("button", { name: /^Part 1/ }).click({ timeout: 20000 });
  await part.getByRole("textbox", { name: "2. Paste your chat's answer" }).fill(bad);
  await part.getByRole("button", { name: "Check and add" }).click();
  await expect(part.getByTestId("pack-result")).toContainText(`${bad} is not allowed`);
  await expect(part.getByTestId("pack-result")).toContainText("Nothing was added.");
  await expect(part.locator("img")).toHaveCount(0);
  await expect(part.getByRole("textbox", { name: "2. Paste your chat's answer" })).toHaveValue(bad);   // nothing went in: what was pasted stays
  expect(await noSideScroll(page)).toBe(true);
  expect(server.errors).toEqual([]);
});

test("a roadmap deleted while the answer was being checked says so", async ({ page }) => {
  const server = await open(page, SIZES.laptop, `/c/${R}/pack`, { refuse: { status: 404, detail: "roadmap not found" } });
  const part = firstPart(page);
  await part.getByRole("button", { name: /^Part 1/ }).click({ timeout: 20000 });
  await part.getByRole("textbox", { name: "2. Paste your chat's answer" }).fill(ANSWER);
  await part.getByRole("button", { name: "Check and add" }).click();
  await expect(part.getByRole("alert")).toContainText("roadmap not found");
  await expect(part.getByTestId("pack-result")).toHaveCount(0);
  expect(server.errors).toEqual([]);
});
