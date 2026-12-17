"use client";
// SH-16: the animate-ui tooltip (Radix underneath: focus and hover both open it, Escape closes it) with the console's
// one easing instead of the registry's spring. Use it for explanations a reader may need, not for decoration.
import { Tooltip, TooltipContent, TooltipPortal, TooltipTrigger } from "@/components/animate-ui/primitives/radix/tooltip";
import { FAST } from "@/lib/motion";

export function Hint({ label, children, side = "top" }: { label: React.ReactNode; children: React.ReactElement; side?: "top" | "bottom" | "left" | "right" }) {
  return (
    <Tooltip delayDuration={250}>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipPortal>
        <TooltipContent side={side} sideOffset={6} transition={FAST} initial={{ opacity: 0, y: 2 }} animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: 2 }}
          className="z-50 max-w-72 rounded-lg bg-vault px-3 py-2 text-[.8rem] leading-snug text-white shadow-[0_8px_24px_-12px_rgb(14_42_51/.6)]">
          {label}
        </TooltipContent>
      </TooltipPortal>
    </Tooltip>
  );
}
