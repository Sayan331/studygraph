"use client";
/**
 * useMounted.ts - false on the server and during hydration, true in the browser afterwards.
 * Why: React Flow needs a real element size, so the landing page draws it only in the browser; the server renders a same-sized placeholder.
 */
import { useSyncExternalStore } from "react";

const subscribe = () => () => {};
export const useMounted = (): boolean => useSyncExternalStore(subscribe, () => true, () => false);
