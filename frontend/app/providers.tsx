"use client";
/**
 * providers.tsx - client-side providers: React Query (server data, polling) for the whole app.
 * Why: Next.js layouts are server components; anything that needs React state goes in a "use client" file like this one.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useSettings } from "@/lib/settings";

export function Providers({ children }: { children: React.ReactNode }) {
  // Load the saved BYOK settings from localStorage once, for every page (not only Settings and New), so any button that starts a job has the key.
  useEffect(() => { void useSettings.persist.rehydrate(); }, []);
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } }));
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
