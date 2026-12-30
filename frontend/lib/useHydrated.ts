"use client";
import { useEffect, useState } from "react";
import { useSettings } from "./settings";

export function useHydrated(): boolean {
  const [done, setDone] = useState(false);
  useEffect(() => {
    void Promise.resolve(useSettings.persist.rehydrate()).then(() => setDone(true));
  }, []);
  return done;
}
