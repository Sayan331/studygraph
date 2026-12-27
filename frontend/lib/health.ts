/**
 * health.ts - what GET /health says about the server, asked once and shared.
 * Why: the landing page's footer shows whether the server is awake, the top bar shows "Projects" only when the server has it switched on, and
 * "New roadmap" shows the subject form only when that is switched on.
 */
import { useQuery } from "@tanstack/react-query";
import { API_URL } from "./config";

export type Health = { status: string; commit?: string | null; projects?: boolean; subjects?: boolean };

export function useHealth() {
  return useQuery({ queryKey: ["health"], retry: false, queryFn: async (): Promise<Health> => {
    const r = await fetch(`${API_URL}/health`);
    if (!r.ok) throw new Error("down");
    return r.json();
  } });
}
