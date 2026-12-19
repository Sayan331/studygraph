"use client";
/**
 * useHydrated.ts - true once the browser has loaded the saved settings from localStorage.
 * Why: the server renders without localStorage, so the first browser render must match it; after mount we load the saved
 * settings and then show them. Without this, React warns about a server/browser mismatch.
 */
import { useEffect, useState } from "react";
import { useSettings } from "./settings";

export function useHydrated(): boolean {
  const [done, setDone] = useState(false);
  useEffect(() => {
    void Promise.resolve(useSettings.persist.rehydrate()).then(() => setDone(true));
  }, []);
  return done;
}
