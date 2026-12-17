// SH-16: one easing curve and two durations for every transition in the console (no springs, no loops).
export const EASE = [0.2, 0, 0, 1] as const;
export const FAST = { duration: 0.16, ease: EASE };
export const BASE = { duration: 0.24, ease: EASE };
