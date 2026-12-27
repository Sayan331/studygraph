/**
 * publicMocks.ts - the API as a signed-out visitor meets it, for 14-public.spec.ts.
 * The curated roadmap's address is the real one (the home page only offers that); its content is made up, or saved answers from CURATED_DATA.
 */
import type { Page, Route } from "@playwright/test";
import { signedIn } from "./auth";
import type { Data } from "./curatedMocks";

export const CURATED_ID = "4bad46a5-35ee-4914-88a3-0706ef011e47";

/** The data as it is once published: the real address, flagged public, nothing ticked. The made-up data gets one stage with nothing marked. */
export function publicData(data: Data): Data {
  const copy = structuredClone(data);
  copy.overview.id = CURATED_ID;
  copy.overview.is_sample = true;
  copy.overview.progress = { ...copy.overview.progress, done: 0, percent: 0, done_concept_ids: [] };
  if (copy.overview.stages.every((s) => s.modules.some((m) => m.interview_ids.length))) {
    const stage = copy.overview.stages[7]!;
    for (const m of stage.modules) m.interview_ids = [];
    for (const extra of Object.values(copy.stages[stage.id]!.extras)) extra.interview_first = false;
  }
  for (const view of Object.values(copy.stages)) {
    view.roadmap = { ...view.roadmap, id: CURATED_ID, is_sample: true, progress: copy.overview.progress };
    view.steps = view.steps.map((s) => ({ ...s, done: false }));
  }
  return copy;
}

type Options = { overview?: (route: Route) => Promise<void>; signedInAs?: boolean };

export async function serve(page: Page, data: Data, viewport: { width: number; height: number }, options: Options = {}): Promise<{ overviewTokens: (string | undefined)[] }> {
  const overviewTokens: (string | undefined)[] = [];
  if (options.signedInAs) await signedIn(page);
  await page.route((url) => url.port === "8000", (route) => {
    const p = new URL(route.request().url()).pathname;
    if (p === "/health") return route.fulfill({ json: { status: "ok", commit: "0000000", dirty: false, fingerprint: "x" } });
    if (p === "/me") return route.fulfill({ json: { email: "ada@example.com", email_verified: true, invited: false } });
    if (p === "/roadmaps") return route.fulfill({ json: { roadmaps: [] } });
    if (p === `/roadmaps/${CURATED_ID}/stages`) {
      overviewTokens.push(route.request().headers().authorization);
      return options.overview ? options.overview(route) : route.fulfill({ json: data.overview });
    }
    const stage = p.startsWith(`/roadmaps/${CURATED_ID}/stages/`) ? data.stages[decodeURIComponent(p.split("/").pop()!)] : undefined;
    if (stage) return route.fulfill({ json: stage });
    return route.abort();
  });
  await page.setViewportSize(viewport);
  return { overviewTokens };
}
