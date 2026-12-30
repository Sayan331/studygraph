import type { APIRequestContext } from "@playwright/test";

export const API = "http://127.0.0.1:8000";
export const SAMPLE_ID = "95b3e170-6f94-41ab-bd98-c7fd4907548c";

type Roadmap = { concepts: { id: string; slug: string; title: string }[]; study_order: string[]; progress: { done: number; total: number; percent: number; done_concept_ids: string[] } };

export async function getSample(request: APIRequestContext): Promise<Roadmap> {
  return (await request.get(`${API}/roadmaps/${SAMPLE_ID}`)).json();
}

export async function setDone(request: APIRequestContext, conceptId: string, done: boolean): Promise<void> {
  const r = await request.put(`${API}/roadmaps/${SAMPLE_ID}/progress/${conceptId}`, { data: { done } });
  if (!r.ok()) throw new Error(`PUT progress failed: ${r.status()}`);
}

export async function resetProgress(request: APIRequestContext): Promise<void> {
  // Clear persisted sample progress so browser tests run independently.
  for (const id of (await getSample(request)).progress.done_concept_ids) await setDone(request, id, false);
}
