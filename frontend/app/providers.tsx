"use client";
/**
 * providers.tsx - client-side providers: React Query (server data, polling) for the whole app, and the sign-in listener.
 * Why: Next.js layouts are server components; anything that needs React state goes in a "use client" file like this one.
 */
import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { Suspense, useEffect, useRef, useState } from "react";
import { JobBanner } from "@/components/JobBanner";
import { startAuth, useAuth } from "@/lib/authStore";
import { useSettings } from "@/lib/settings";

/** Throw away every cached answer when the signed-in learner goes away or changes: one learner's roadmaps must never show for another. */
function ForgetOnUserChange() {
  const qc = useQueryClient();
  const id = useAuth((s) => s.user?.id ?? null);
  const previous = useRef<string | null>(null);
  useEffect(() => {
    if (previous.current !== null && previous.current !== id) qc.clear();
    previous.current = id;
  }, [id, qc]);
  return null;
}

export function Providers({ children }: { children: React.ReactNode }) {
  // Load the saved BYOK settings from localStorage once, for every page (not only Settings and New), so any button that starts a job has the key.
  useEffect(() => { void useSettings.persist.rehydrate(); startAuth(); }, []);
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } }));
  return <QueryClientProvider client={client}><ForgetOnUserChange />{children}<Suspense fallback={null}><JobBanner /></Suspense></QueryClientProvider>;
}
