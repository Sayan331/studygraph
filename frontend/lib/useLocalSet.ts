"use client";
/**
 * useLocalSet.ts - a set of strings saved in this browser's localStorage (used for the Path view's "done" checkboxes).
 * Why: useSyncExternalStore is React's way to read an outside store (localStorage) without effects; it returns the empty set on the server.
 */
import { useCallback, useMemo, useSyncExternalStore } from "react";

const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

export function useLocalSet(key: string): [Set<string>, (item: string) => void] {
  const subscribe = useCallback((cb: () => void) => { listeners.add(cb); window.addEventListener("storage", cb); return () => { listeners.delete(cb); window.removeEventListener("storage", cb); }; }, []);
  const raw = useSyncExternalStore(subscribe, () => localStorage.getItem(key) ?? "[]", () => "[]");
  const set = useMemo(() => { try { return new Set(JSON.parse(raw) as string[]); } catch { return new Set<string>(); } }, [raw]);
  const toggle = useCallback((item: string) => {
    const next = new Set(set);
    if (next.has(item)) next.delete(item); else next.add(item);
    localStorage.setItem(key, JSON.stringify([...next]));
    emit();
  }, [key, set]);
  return [set, toggle];
}
