"use client";
// SH-16: every list in the console is one TanStack Table (v9). Rows arrive from the server render (the bearer never
// leaves the server); the table sorts and filters the rows on this page only, and says so. Sort order and row density
// persist in the prefs store. NFR-12 (from OM-21's KeyTable): j / k move between rows and Enter opens the row's first
// link while no control has focus; the active row carries aria-current and a visible ring.
import {
  columnFilteringFeature, createColumnHelper, createFilteredRowModel, createSortedRowModel, filterFn_includesString,
  functionalUpdate, globalFilteringFeature, rowSortingFeature, sortFn_alphanumeric, sortFn_basic, sortFn_text, tableFeatures,
  useTable, type RowData, type SortingState,
} from "@tanstack/react-table";
import { useSelector } from "@tanstack/react-store";
import { AnimatePresence, motion } from "motion/react";
import { ArrowDown, ArrowUp, ArrowUpDown, Rows3, Rows4, Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { prefsStore, setDensity, setSort, type TableId } from "@/lib/prefs";
import { FAST } from "@/lib/motion";

const features = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: { alphanumeric: sortFn_alphanumeric, text: sortFn_text, basic: sortFn_basic },
  columnFilteringFeature,
  globalFilteringFeature,
  filteredRowModel: createFilteredRowModel(),
  filterFns: { includesString: filterFn_includesString },
});

/** One column: `value` is what sorts and filters (plain text or a number); `cell` is what renders. */
export type Spec<T> = {
  id: string;
  header: string;
  value: (row: T) => string | number;
  cell?: (row: T) => ReactNode;
  num?: boolean;
  sortable?: boolean;
  className?: string;
};

const EMPTY: SortingState = [];

export function DataTable<T extends RowData>({ id, caption, data, specs, rowKey }: {
  id: TableId; caption: string; data: T[]; specs: Spec<T>[]; rowKey: (row: T) => string;
}) {
  const columns = useMemo(() => {
    const h = createColumnHelper<typeof features, T>();
    return h.columns(specs.map((s) => h.accessor((r: T) => s.value(r), {
      id: s.id,
      header: s.header,
      enableSorting: s.sortable !== false,
      sortFn: s.num ? "basic" : "alphanumeric",
      cell: ({ row }) => (s.cell ? s.cell(row.original) : s.value(row.original)),
    })));
  }, [specs]);
  const sorting = useSelector(prefsStore, (p) => p.sort[id] ?? EMPTY);
  const density = useSelector(prefsStore, (p) => p.density);
  const [filter, setFilter] = useState("");
  const table = useTable({
    features, columns, data,
    state: { sorting, globalFilter: filter },
    onSortingChange: (u) => setSort(id, functionalUpdate(u, sorting)),
    onGlobalFilterChange: (u) => setFilter(String(functionalUpdate(u, filter) ?? "")),
    globalFilterFn: "includesString",
    getRowId: (r) => rowKey(r),
  });
  const rows = table.getRowModel().rows;
  const ref = useRef<HTMLTableElement>(null);
  const [active, setActive] = useState(-1);
  useEffect(() => setActive(-1), [filter, sorting]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
      if (t && t.closest("input, select, textarea, button, a, [contenteditable], [role=button]")) return;
      if (rows.length === 0) return;
      if (e.key === "j" || e.key === "k") {
        e.preventDefault();
        setActive((i) => Math.max(0, Math.min(rows.length - 1, i + (e.key === "j" ? 1 : -1))));
      } else if (e.key === "Enter" && active >= 0) {
        ref.current?.querySelectorAll<HTMLTableRowElement>("tbody tr")[active]?.querySelector<HTMLAnchorElement>("a")?.click();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, rows.length]);

  useEffect(() => {
    if (active >= 0) ref.current?.querySelectorAll<HTMLTableRowElement>("tbody tr")[active]?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const searchId = `${id}-filter`;
  return (
    <div className="data-table">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div className="relative">
          <label htmlFor={searchId} className="sr-only">Filter rows on this page</label>
          <Search aria-hidden size={16} strokeWidth={1.75} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-ink-2" />
          <input id={searchId} type="search" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter rows on this page"
            className="h-9 w-72 min-w-0 rounded-lg pl-9" autoComplete="off" />
        </div>
        <div className="flex items-center gap-3 text-sm text-ink-2">
          <span aria-live="polite" className="tabular-nums">
            {filter ? `${rows.length} of ${data.length} match` : `${data.length} ${data.length === 1 ? "row" : "rows"}`}
          </span>
          <div role="group" aria-label="Row density" className="segmented">
            <button type="button" aria-pressed={density === "comfortable"} onClick={() => setDensity("comfortable")} title="Comfortable rows">
              <Rows3 aria-hidden size={16} strokeWidth={1.75} /><span className="sr-only">Comfortable rows</span>
            </button>
            <button type="button" aria-pressed={density === "compact"} onClick={() => setDensity("compact")} title="Compact rows">
              <Rows4 aria-hidden size={16} strokeWidth={1.75} /><span className="sr-only">Compact rows</span>
            </button>
          </div>
        </div>
      </div>
      <table className="gb" ref={ref} data-density={density}>
        <caption className="text-left text-[.82rem] text-ink-2" style={{ captionSide: "bottom", paddingTop: ".5rem" }}>
          {caption} · <kbd>j</kbd>/<kbd>k</kbd> to move, <kbd>Enter</kbd> to open{sorting.length > 0 ? " · sorted on this page" : ""}
        </caption>
        <thead>
          {table.getHeaderGroups().map((g) => (
            <tr key={g.id}>
              {g.headers.map((hd) => {
                const spec = specs.find((s) => s.id === hd.column.id);
                const dir = hd.column.getIsSorted();
                const Icon = dir === "asc" ? ArrowUp : dir === "desc" ? ArrowDown : ArrowUpDown;
                return (
                  <th key={hd.id} className={spec?.num ? "num" : undefined}
                    aria-sort={dir === "asc" ? "ascending" : dir === "desc" ? "descending" : undefined}>
                    {hd.column.getCanSort() ? (
                      <button type="button" className="sort" onClick={hd.column.getToggleSortingHandler()}>
                        {spec?.header}
                        <Icon aria-hidden size={14} strokeWidth={1.75} className={dir ? "text-teal" : "opacity-40"} />
                      </button>
                    ) : spec?.header}
                  </th>
                );
              })}
            </tr>
          ))}
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={row.id} data-active={i === active} aria-current={i === active ? "true" : undefined}>
              {row.getAllCells().map((cell) => {
                const spec = specs.find((s) => s.id === cell.column.id);
                return (
                  <td key={cell.id} className={[spec?.num ? "num" : "", spec?.className ?? ""].join(" ").trim() || undefined}>
                    <table.FlexRender cell={cell} />
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <AnimatePresence initial={false}>
        {filter && rows.length === 0 && (
          <motion.p key="none" className="notice" role="status" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={FAST}>
            No rows on this page match “{filter}”.{" "}
            <button type="button" className="link" onClick={() => setFilter("")}>Clear the filter</button>
          </motion.p>
        )}
      </AnimatePresence>
    </div>
  );
}
