"use client";
// SH-16: the guided tour (NextStep.js: App Router aware, crosses routes, motion-animated spotlight). The card is ours so
// it matches the console and stays keyboard-usable: Next / Back / Skip are real buttons, Esc closes (NextStep default).
import { motion } from "motion/react";
import { useRouter } from "next/navigation";
import { NextStep, NextStepProvider, useNextStep, type CardComponentProps } from "nextstepjs";
import { STEPS, TOUR } from "./steps";

function Card({ step, currentStep, totalSteps, nextStep, prevStep, skipTour, arrow }: CardComponentProps) {
  const last = currentStep === totalSteps - 1;
  return (
    <motion.div className="tour-card" role="dialog" aria-modal="false" aria-labelledby="tour-title"
      initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.2 }}>
      <div className="mb-2 flex items-center justify-between gap-3 text-xs text-ink-2">
        <span>Step {currentStep + 1} of {totalSteps}</span>
        <div className="h-1 w-24 overflow-hidden rounded-full bg-rule-soft" aria-hidden>
          <motion.div className="h-full bg-teal" animate={{ width: `${((currentStep + 1) / totalSteps) * 100}%` }} />
        </div>
      </div>
      <h2 id="tour-title">{step.title}</h2>
      <div className="body">{step.content}</div>
      <div className="mt-3 flex items-center gap-2">
        {skipTour && !last && <button type="button" className="mr-auto border-transparent px-2 text-ink-2" onClick={skipTour}>Skip tour</button>}
        {currentStep > 0 && <button type="button" className={last ? "mr-auto" : ""} onClick={prevStep}>Back</button>}
        <button type="button" className="border-teal bg-teal text-white" onClick={last ? skipTour : nextStep} autoFocus>
          {last ? "Finish" : "Next"}
        </button>
      </div>
      {arrow}
    </motion.div>
  );
}

export function TourProvider({ children }: { children: React.ReactNode }) {
  return (
    <NextStepProvider>
      <NextStep steps={STEPS} cardComponent={Card} shadowRgb="14, 42, 51" shadowOpacity="0.55" disableConsoleLogs
        cardTransition={{ type: "spring", bounce: 0.15, duration: 0.45 }}>
        {children}
      </NextStep>
    </NextStepProvider>
  );
}

/** Starts the tour from its first page (the overview), wherever the reviewer is. */
export function TourButton({ className = "tour", children = "Take the tour" }: { className?: string; children?: React.ReactNode }) {
  const { startNextStep } = useNextStep();
  const router = useRouter();
  return (
    <button type="button" className={className} data-testid="start-tour"
      onClick={() => { router.push("/"); startNextStep(TOUR); }}>
      {children}
    </button>
  );
}
