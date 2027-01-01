import { afterEach, expect, it, vi } from "vitest";
import { getPublicPath } from "@/lib/api";
import { API_URL } from "@/lib/config";
import { pathView } from "@/lib/schemas";
import { publicPath } from "../samplePath";

const id = publicPath.roadmap_id;

afterEach(() => vi.unstubAllGlobals());

it("requests the public path without credentials and parses the current resources", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json(publicPath));
  vi.stubGlobal("fetch", fetch);
  expect(await getPublicPath(id)).toEqual(pathView.parse(publicPath));
  expect(fetch).toHaveBeenCalledWith(`${API_URL}/roadmaps/${id}/path`, { signal: expect.any(AbortSignal) });
});

it("returns no data for a failed request, invalid response or different roadmap", async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError("Offline"))
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ steps: null }))
    .mockResolvedValueOnce(Response.json({ ...publicPath, roadmap_id: "other" }));
  vi.stubGlobal("fetch", fetch);
  for (let i = 0; i < 4; i++) expect(await getPublicPath(id)).toBeNull();
});
