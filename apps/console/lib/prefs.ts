// SH-16: display preferences in a TanStack Store, persisted to localStorage under one key. Only display choices live
// here (row density, whether the overview animation runs, per-table sort). Never a token, a user id or API data: the
// parser drops every field it does not know, and anything unreadable falls back to the defaults.
import { createStore } from "@tanstack/react-store";

export const TABLES = ["approvals", "runs", "breaks", "campaigns"] as const;
export type TableId = (typeof TABLES)[number];
export type SortEntry = { id: string; desc: boolean };
export type Density = "comfortable" | "compact";
export type Prefs = { density: Density; motion: "auto" | "paused"; sort: Partial<Record<TableId, SortEntry[]>> };

export const DEFAULT_PREFS: Prefs = { density: "comfortable", motion: "auto", sort: {} };
export const PREFS_KEY = "sl.console.prefs.v1";

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const isSort = (v: unknown): v is SortEntry => isObj(v) && typeof v.id === "string" && v.id.length <= 40 && typeof v.desc === "boolean";

export function parsePrefs(raw: string | null): Prefs {
  let v: unknown;
  try { v = raw ? JSON.parse(raw) : null; } catch { return DEFAULT_PREFS; }
  if (!isObj(v)) return DEFAULT_PREFS;
  const density = v.density ?? DEFAULT_PREFS.density;
  const motion = v.motion ?? DEFAULT_PREFS.motion;
  if (density !== "comfortable" && density !== "compact") return DEFAULT_PREFS;
  if (motion !== "auto" && motion !== "paused") return DEFAULT_PREFS;
  if (v.sort !== undefined && !isObj(v.sort)) return DEFAULT_PREFS;
  const sort: Prefs["sort"] = {};
  for (const t of TABLES) {
    const s = isObj(v.sort) ? v.sort[t] : undefined;
    if (Array.isArray(s) && s.length > 0 && s.length <= 3 && s.every(isSort)) sort[t] = s.map(({ id, desc }) => ({ id, desc }));
  }
  return { density, motion, sort };
}

export const serializePrefs = (p: Prefs): string => JSON.stringify({ density: p.density, motion: p.motion, sort: p.sort });

export const prefsStore = createStore<Prefs>(DEFAULT_PREFS);

export const setDensity = (density: Density) => prefsStore.setState((p) => ({ ...p, density }));
export const setMotion = (motion: Prefs["motion"]) => prefsStore.setState((p) => ({ ...p, motion }));
export function setSort(table: TableId, entries: SortEntry[]) {
  prefsStore.setState((p) => {
    const sort = { ...p.sort };
    if (entries.length === 0) delete sort[table];
    else sort[table] = entries.slice(0, 3).map(({ id, desc }) => ({ id, desc }));
    return { ...p, sort };
  });
}

/** Browser only: load once, then write every change back. Returns the unsubscribe. */
export function persistPrefs(storage: Storage): () => void {
  prefsStore.setState(() => parsePrefs(storage.getItem(PREFS_KEY)));
  const sub = prefsStore.subscribe((p) => {
    try { storage.setItem(PREFS_KEY, serializePrefs(p)); } catch { /* storage full or blocked: prefs stay in memory */ }
  });
  return () => sub.unsubscribe();
}
