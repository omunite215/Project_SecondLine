"use client";
// SH-16: the overview's one moving piece. A proposal token travels the trust chain (golden rule 1): the agent proposes,
// the gateway authorizes, the ledger commits, the grader scores, the supervisor may halt what comes next. Every other
// pass the gateway refuses it, to show that a refusal stops the action where it happens. Reduced motion: a still chain.
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { Bot, ClipboardCheck, Landmark, ShieldCheck, Siren } from "lucide-react";
import Link from "next/link";
import { useSelector } from "@tanstack/react-store";
import { useEffect, useState } from "react";
import { BASE } from "@/lib/motion";
import { prefsStore, setMotion } from "@/lib/prefs";

const STATIONS = [
  { id: "agent", name: "Agent", verb: "proposes", detail: "LangGraph agent over an unprivileged MCP tool surface", href: "/runs", Icon: Bot },
  { id: "gateway", name: "Gateway", verb: "authorizes", detail: "identity, schema, budgets, OPA policy, action digest", href: "/runs", Icon: ShieldCheck },
  { id: "ledger", name: "Ledger", verb: "commits", detail: "pre-commit verifier, decimals, signed receipts, holds", href: "/approvals", Icon: Landmark },
  { id: "grader", name: "Grader", verb: "scores", detail: "independent oracle against hidden truth", href: "/validation", Icon: ClipboardCheck },
  { id: "supervisor", name: "Supervisor", verb: "may halt", detail: "async watch; halts future actions, never undoes a commit", href: "/runs", Icon: Siren },
] as const;

const STEP_MS = 1100;

export function Pipeline() {
  const reduced = useReducedMotion();
  // WCAG 2.2.2: moving content can be paused; the choice persists (prefs store → localStorage).
  const paused = useSelector(prefsStore, (p) => p.motion === "paused");
  const still = !!reduced;
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (still || paused) return;
    const t = setInterval(() => setTick((x) => x + 1), STEP_MS);
    return () => clearInterval(t);
  }, [still, paused]);

  const cycle = Math.floor(tick / 6);
  const denied = cycle % 2 === 1;
  const raw = tick % 6; // 0..4 = at a station, 5 = pause before the next pass
  const at = denied ? Math.min(raw, 1) : Math.min(raw, 4);
  const outcome = raw === 0 ? "proposed" : denied ? "POLICY_DENIED" : at >= 2 ? "committed" : "allowed";

  return (
    <section id="tour-pipeline" aria-labelledby="pipeline-title" className="relative overflow-hidden rounded-2xl bg-vault px-6 pb-7 pt-6 text-vault-ink">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-2xl">
          <h2 id="pipeline-title" className="m-0 text-[1.6rem] leading-tight font-semibold tracking-tight text-white">
            The agent proposes. Deterministic code decides.
          </h2>
          <p className="mt-2 mb-0 text-[.95rem] text-vault-ink-2">
            Every action an LLM agent wants to take on the ledger passes these five stations in order. Any station that
            can&apos;t verify what it needs refuses with a typed error, and nothing moves.
          </p>
        </div>
        {!still && (
          <div className="flex items-center gap-3">
          <button type="button" onClick={() => setMotion(paused ? "auto" : "paused")} aria-pressed={paused}
            className="border-vault-line bg-transparent px-3 py-1 text-sm text-white hover:bg-vault-2">
            {paused ? "Play" : "Pause"} animation
          </button>
          <p className="m-0 text-sm text-vault-ink-2" aria-live="off">
            Example action:{" "}
            <AnimatePresence mode="wait">
              <motion.span key={outcome} initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={BASE}
                className={`inline-block rounded-full px-2.5 py-0.5 font-mono text-xs font-semibold ${outcome === "POLICY_DENIED" ? "bg-reject text-white" : "bg-teal text-white"}`}>
                {outcome}
              </motion.span>
            </AnimatePresence>
          </p>
          </div>
        )}
      </div>

      <div className="relative mt-7">
        <div aria-hidden className="absolute top-[2.15rem] right-[10%] left-[10%] hidden h-0.5 bg-vault-2 sm:block" />
        {!still && (
          <motion.div aria-hidden className="absolute top-[2.15rem] left-[10%] hidden h-0.5 origin-left sm:block"
            style={{ width: "80%" }} animate={{ scaleX: at / 4, backgroundColor: denied && raw >= 1 ? "#b4372b" : "#0b7a6f" }}
            transition={{ ...BASE, duration: 0.6 }} />
        )}
      <ol className="relative grid grid-cols-1 gap-3 sm:grid-cols-5" aria-label="Trust chain, in order">
        {STATIONS.map((s, i) => {
          const reached = still || i <= at;
          const refusedHere = !still && denied && i === 1 && raw >= 1;
          return (
            <li key={s.id} id={`station-${s.id}`} className="relative flex flex-col items-center text-center">
              <motion.span
                className="relative z-10 grid h-[4.3rem] w-[4.3rem] place-items-center rounded-full border-2"
                animate={{
                  borderColor: refusedHere ? "#e1786c" : reached ? "#3fb5a6" : "#2b5862",
                  backgroundColor: refusedHere ? "#5a2522" : reached ? "#0f4a4f" : "#12333c",
                }}
                transition={BASE}>
                <s.Icon aria-hidden size={26} strokeWidth={1.7} className={reached ? "text-white" : "text-vault-ink-3"} />
                {refusedHere && (
                  <motion.span initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} transition={BASE}
                    className="absolute -top-2 -right-6 rounded bg-reject px-1.5 py-0.5 font-mono text-[.65rem] font-bold text-white">DENY</motion.span>
                )}
              </motion.span>
              <Link href={s.href} className="mt-3 text-[1.02rem] font-bold text-white no-underline hover:underline">
                {s.name} <span className="font-normal text-vault-ink-2">{s.verb}</span>
              </Link>
              <span className="mt-1 max-w-[13rem] text-[.8rem] leading-snug text-vault-ink-3">{s.detail}</span>
            </li>
          );
        })}
      </ol>
      </div>
    </section>
  );
}
