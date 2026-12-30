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
