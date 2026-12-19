"use client";
/**
 * useMediaQuery.ts - "is the screen phone-sized?" for choosing the default tab and the panel style.
 * Returns null until the browser has answered, so the server and first browser render agree (no hydration mismatch).
 */
import { useEffect, useState } from "react";

export function useMediaQuery(query: string): boolean | null {
  const [matches, setMatches] = useState<boolean | null>(null);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const update = () => setMatches(mq.matches);
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, [query]);
  return matches;
}

export const PHONE_QUERY = "(max-width: 700px)";
