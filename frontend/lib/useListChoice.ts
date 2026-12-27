"use client";
/**
 * useListChoice.ts - which list of a curated roadmap the learner chose, "Interview first" or "Full roadmap", remembered in this browser.
 * Why: the choice should still be there on the next visit. It is only a view setting, so it stays in localStorage and is not sent anywhere.
 * A first visit opens on "Interview first": the shorter list is the one to start with.
 */
import { useCallback, useSyncExternalStore } from "react";

export type ListChoice = "full" | "interview";
export const LIST_KEY = "studygraph.curatedList";

const listeners = new Set<() => void>();
let chosen: ListChoice | null = null;          // kept here too, so the switch still works when the browser refuses storage

function read(): ListChoice {
  if (chosen) return chosen;
  try { return window.localStorage.getItem(LIST_KEY) === "full" ? "full" : "interview"; } catch { return "interview"; }
}

const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };

export function useListChoice(): [ListChoice, (next: ListChoice) => void] {
  const value = useSyncExternalStore(subscribe, read, () => "interview" as const);
  const choose = useCallback((next: ListChoice) => {
    chosen = next;
    try { window.localStorage.setItem(LIST_KEY, next); } catch { /* storage refused: the choice lasts until the page is closed */ }
    listeners.forEach((l) => l());
  }, []);
  return [value, choose];
}
