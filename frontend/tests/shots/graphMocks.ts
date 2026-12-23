/**
 * graphMocks.ts - made-up roadmaps of any size for the graph tests, and a fully mocked API (nothing reaches a server, nothing is spent).
 * Why: the graph must be checked at sizes no stored roadmap has yet (35 concepts, and 100 for the planned larger planner).
 */
import type { Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { signedIn } from "./auth";

const read = (f: string) => JSON.parse(fs.readFileSync(path.join(__dirname, "../../lib/sample", f), "utf-8"));
export const sample = read("roadmap.json");
const samplePath = read("path.json");

const id = (kind: number, n: number) => `0000000${kind}-0000-4000-8000-${String(n).padStart(12, "0")}`;

export function mockRoadmap(concepts: number, modules: number) {
  const names = ["Basics", "Core Ideas", "Data Handling", "Storage and Indexing", "Query Processing", "Concurrency", "Reliability", "Evaluation and Testing"];
  const mods = Array.from({ length: modules }, (_, i) => ({ id: id(1, i), slug: `m${i}`, title: `${names[i % names.length]} ${i + 1}`, position: i }));
  const per = Math.ceil(concepts / modules);
  const cons = Array.from({ length: concepts }, (_, i) => {
    const m = Math.floor(i / per);
    return { ...sample.concepts[i % sample.concepts.length], id: id(2, i), slug: `m${m}.c${i}`, title: `Concept ${i + 1} of ${names[m % names.length]}`, module_id: mods[m]!.id };
  });
  const edges: { source: string; target: string; kind: string }[] = [];
  cons.forEach((c, i) => {
    if (i % per !== 0) edges.push({ source: cons[i - (i % per > 2 ? 2 : 1)]!.slug, target: c.slug, kind: "prerequisite" });
    else if (i >= per) edges.push({ source: cons[i - per + Math.min(1, per - 1)]!.slug, target: c.slug, kind: "prerequisite" });
  });
  return { ...sample, id: id(3, concepts), title: `Made-up roadmap (${concepts} concepts)`, is_sample: false, latest_job: null, modules: mods, concepts: cons, edges, study_order: cons.map((c) => c.slug),
    progress: { done: 0, total: concepts, percent: 0, done_concept_ids: [] } };
}

/** Sample = the real 26 concepts with its first two modules prepared, so the "Prepare this module" buttons show. */
export async function openGraph(page: Page, roadmap: { id: string; modules: { id: string; position: number }[] }, viewport: { width: number; height: number }) {
  await signedIn(page);
  const firstTwo = new Set([...roadmap.modules].sort((a, b) => a.position - b.position).slice(0, 2).map((m) => m.id));
  const steps = samplePath.steps.filter((s: { module_id: string }) => firstTwo.has(s.module_id));
  await page.route((url) => url.port === "8000", (route) => {
    const p = new URL(route.request().url()).pathname;
    if (p === "/me") return route.fulfill({ json: { email: "ada@example.com", email_verified: true, invited: true } });
    if (p === `/roadmaps/${roadmap.id}`) return route.fulfill({ json: roadmap });
    if (p === `/roadmaps/${roadmap.id}/path`) return route.fulfill({ json: { ...samplePath, steps } });
    return route.abort();
  });
  await page.setViewportSize(viewport);
  await page.goto(`/r/${roadmap.id}`);
  await page.getByRole("tab", { name: "Graph" }).click();
  await page.locator(".react-flow__node-concept").first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(600);
}
