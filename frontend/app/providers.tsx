"use client";
import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { Suspense, useEffect, useRef, useState } from "react";
import { JobBanner } from "@/components/JobBanner";
import { startAuth, useAuth } from "@/lib/authStore";
import { useSettings } from "@/lib/settings";

// Clear cached data on account changes to avoid showing another user's roadmaps.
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
  // Hydrate saved keys before job actions can read settings.
  useEffect(() => { void useSettings.persist.rehydrate(); startAuth(); }, []);
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } }));
  return <QueryClientProvider client={client}><ForgetOnUserChange />{children}<Suspense fallback={null}><JobBanner /></Suspense></QueryClientProvider>;
}
