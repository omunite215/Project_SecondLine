"use client";
// SH-16: a field's first validation error, tied to its control by id (aria-describedby). Not a live region by itself:
// pass `alert` for the one message that should be announced after a submit attempt.
import { AnimatePresence, motion } from "motion/react";
import { FAST } from "@/lib/motion";

export function FieldError({ id, errors, alert = false }: { id: string; errors: unknown[]; alert?: boolean }) {
  const msg = errors.find((e): e is string => typeof e === "string");
  return (
    <AnimatePresence initial={false}>
      {msg && (
        <motion.p key={msg} id={id} role={alert ? "alert" : undefined} className="field-error"
          initial={{ opacity: 0, y: -2 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={FAST}>
          {msg}
        </motion.p>
      )}
    </AnimatePresence>
  );
}
