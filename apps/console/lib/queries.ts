"use client";
// SH-16: the console's client queries. Each one reads a console route handler (same origin, cookie auth).
import { queryOptions } from "@tanstack/react-query";
import type { OverviewCounts } from "./overview";

export const OVERVIEW_POLL_MS = 15_000;

export const overviewQuery = queryOptions({
  queryKey: ["overview"],
  queryFn: async ({ signal }): Promise<OverviewCounts> => {
    const r = await fetch("/api/overview", { signal, cache: "no-store" });
    if (!r.ok) throw new Error(`overview: HTTP ${r.status}`);
    return (await r.json()) as OverviewCounts;
  },
  refetchInterval: OVERVIEW_POLL_MS,
});
