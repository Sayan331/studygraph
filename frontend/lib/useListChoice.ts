"use client";
import { useCallback, useSyncExternalStore } from "react";

export type ListChoice = "full" | "interview";
export const LIST_KEY = "studygraph.curatedList";

const listeners = new Set<() => void>();
let chosen: ListChoice | null = null;

function read(): ListChoice {
  if (chosen) return chosen;
  try { return window.localStorage.getItem(LIST_KEY) === "full" ? "full" : "interview"; } catch { return "interview"; }
}

const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };

export function useListChoice(): [ListChoice, (next: ListChoice) => void] {
  const value = useSyncExternalStore(subscribe, read, () => "interview" as const);
  const choose = useCallback((next: ListChoice) => {
    chosen = next;
    try { window.localStorage.setItem(LIST_KEY, next); } catch { /* Storage can be blocked; retain the in-memory choice. */ }
    listeners.forEach((l) => l());
  }, []);
  return [value, choose];
}
