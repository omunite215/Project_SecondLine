"use client";
// SH-16: client-side state. TanStack Query caches what the console polls from its own route handlers (never the
// ledger directly: the bearer stays on the server); the prefs store loads from and writes back to localStorage.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { persistPrefs } from "@/lib/prefs";
import { TooltipProvider } from "@/components/animate-ui/primitives/radix/tooltip";

export function Providers({ userId, children }: { userId: string | null; children: React.ReactNode }) {
  const [client] = useState(() => new QueryClient({
    defaultOptions: { queries: { staleTime: 10_000, retry: 1, refetchOnWindowFocus: true } },
  }));
  useEffect(() => persistPrefs(window.localStorage), []);
  // A different reviewer (or none) must never see the previous one's cached counts.
  useEffect(() => () => client.clear(), [client, userId]);
  return <QueryClientProvider client={client}><TooltipProvider delayDuration={250}>{children}</TooltipProvider></QueryClientProvider>;
}
