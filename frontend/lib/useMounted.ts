"use client";
/** React Flow needs a measured element, so render it after mount. */
import { useSyncExternalStore } from "react";

const subscribe = () => () => {};
export const useMounted = (): boolean => useSyncExternalStore(subscribe, () => true, () => false);
