"use client";
/**
 * page.tsx (landing) - step 1 scaffold: proves the browser can reach the API (CORS) by calling GET /health.
 * Why: the first thing to check in a new frontend is the connection; the real landing page comes in a later step.
 */
import { useQuery } from "@tanstack/react-query";
import { API_URL } from "@/lib/config";

type Health = { status: string; commit: string | null; dirty: boolean | null };

export default function Landing() {
  const health = useQuery({ queryKey: ["health"], queryFn: async (): Promise<Health> => (await fetch(`${API_URL}/health`)).json() });
  return (
    <section className="mx-auto max-w-3xl px-5 py-16">
      <h1 className="text-4xl font-bold">Interview-ready study roadmaps</h1>
      <p className="mt-3 text-lg text-muted">Tell StudyGraph a topic; it builds the concept graph and finds the exact video segments that teach each concept.</p>
      <p className="mt-10 text-sm" role="status">
        Backend: {health.isLoading ? "checking…" : health.isError ? "not reachable (is the API running on port 8000?)" : `${health.data?.status} (commit ${health.data?.commit ?? "unknown"})`}
      </p>
    </section>
  );
}
