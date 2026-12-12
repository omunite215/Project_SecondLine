"use client";
// OM-21 NFR-12: j / k move between rows, Enter opens the row's first link — only while no other control has focus,
// so Enter on a focused link or button keeps its own meaning. Rows stay plain table rows (screen readers
// read them as a table); the active row is marked with aria-current and a visible ring.
import { useEffect, useRef, useState } from "react";

export function KeyTable({ caption, children }: { caption: string; children: React.ReactNode }) {
  const ref = useRef<HTMLTableElement>(null);
  const [active, setActive] = useState(-1);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
      if (t && t.closest("input, select, textarea, button, a, [contenteditable], [role=button]")) return;
      const rows = ref.current?.querySelectorAll<HTMLTableRowElement>("tbody tr");
      if (!rows || rows.length === 0) return;
      if (e.key === "j" || e.key === "k") {
        e.preventDefault();
        setActive((i) => Math.max(0, Math.min(rows.length - 1, i + (e.key === "j" ? 1 : -1))));
      } else if (e.key === "Enter" && active >= 0) {
        rows[active]?.querySelector<HTMLAnchorElement>("a")?.click();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active]);

  useEffect(() => {
    const rows = ref.current?.querySelectorAll<HTMLTableRowElement>("tbody tr");
    rows?.forEach((r, i) => {
      r.dataset.active = String(i === active);
      if (i === active) { r.setAttribute("aria-current", "true"); r.scrollIntoView({ block: "nearest" }); }
      else r.removeAttribute("aria-current");
    });
  }, [active]);

  return (
    <table className="gb" ref={ref}>
      <caption className="muted" style={{ textAlign: "left", captionSide: "bottom", paddingTop: ".5rem", fontSize: ".82rem" }}>
        {caption} · <kbd>j</kbd>/<kbd>k</kbd> to move, <kbd>Enter</kbd> to open
      </caption>
      {children}
    </table>
  );
}
