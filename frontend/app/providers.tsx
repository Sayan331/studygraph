"use client";
/**
 * providers.tsx - client-side providers: React Query (server data, polling) for the whole app.
 * Why: Next.js layouts are server components; anything that needs React state goes in a "use client" file like this one.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";

export function Providers({ children }: { children: React.ReactNode }) {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } }));
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
