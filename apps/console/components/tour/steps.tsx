// SH-16: the guided tour. One tour crosses every screen in the order a reviewer meets them; each step points at a real
// element (an id that always renders, even when the API refuses or a list is empty) and says what it shows and which
// rule it demonstrates. /runs/latest and /approvals/latest redirect to the newest run and hold, so the tour works on
// whatever the ledger holds.
import type { Tour } from "nextstepjs";

export const TOUR = "console";

type S = { id: string; title: string; body: React.ReactNode; side?: Tour["steps"][number]["side"]; route?: string };

const step = (s: S, next?: string, prev?: string): Tour["steps"][number] => ({
  title: s.title,
  content: s.body,
  selector: `#${s.id}`,
  side: s.side ?? "bottom",
  showControls: true,
  showSkip: true,
  pointerPadding: 8,
  pointerRadius: 12,
  selectorRetryAttempts: 25,
  selectorRetryDelay: 200,
  scrollOffset: 24,
  nextRoute: next,
  prevRoute: prev,
});

// Pages in tour order; a step that leaves its page names the next page, and the first step of a page names the previous.
const PAGES: { route: string; steps: S[] }[] = [
  {
    route: "/",
    steps: [
      { id: "tour-pipeline", title: "One action, five checks", body: <><p>Second-Line reconciles cash-equity trades and positions for one fictional bank. An LLM agent investigates breaks, but it never touches money directly.</p><p>Every action it wants passes these five stations, left to right. The agent can only <b>propose</b>.</p></> },
      { id: "station-agent", side: "right", title: "1 · The agent proposes", body: <p>A LangGraph agent reads the break's evidence through an unprivileged MCP tool surface and proposes one typed action: an adjustment, a match, an escalation. It holds no credentials that can change the ledger.</p> },
      { id: "station-gateway", title: "2 · The gateway authorizes", body: <p>The policy gateway checks identity, the tool schema, the run's budgets and OPA policy, and hashes the action (the <b>action digest</b>). A failed check returns a typed refusal and nothing moves. It fails closed.</p> },
      { id: "station-ledger", title: "3 · The ledger commits", body: <p>Only the ledger changes financial state. Its pre-commit verifier re-checks evidence versions, the state version and approvals, keeps money in decimals and balanced per currency, and writes a signed receipt for every decision.</p> },
      { id: "station-grader", title: "4 · The grader scores", body: <p>An independent oracle grades each run against hidden truth that the agent, gateway, ledger and this console never see. That truth isolation is why the scores can be trusted.</p> },
      { id: "station-supervisor", side: "left", title: "5 · The supervisor halts", body: <p>An async supervisor watches the event stream for invariant breaches and budget overruns. It can <b>halt future actions</b> of a run, but never undo a commit: history stays append-only.</p> },
      { id: "tour-stats", title: "Live from the ledger", body: <p>These numbers come from the review API right now: holds waiting for a checker, agent runs, halted runs and open breaks. The provenance stamp says where a number comes from; VERIFY means the API doesn't serve its label yet.</p> },
      { id: "tour-nav", title: "Where you work", side: "right", body: <p>Each screen covers one job: approve holds, read run traces, work the break queue, check experiment results and replay runs. Press <b>j</b> / <b>k</b> to move through any table and <b>Enter</b> to open a row.</p> },
      { id: "tour-who", title: "Who you are signed in as", side: "right", body: <p>Your reviewer token lives in an httpOnly cookie that only the console server reads; the browser never holds it. Your role decides what the ledger lets you do, and the ledger re-checks it on every call.</p> },
    ],
  },
  {
    route: "/approvals",
    steps: [
      { id: "tour-approvals", title: "The checker inbox", body: <p>When policy answers <b>REVIEW_REQUIRED</b> (booking corrections and corporate actions, for example), the action is <b>held</b> here instead of committed. Nothing changes until a checker decides.</p> },
      { id: "tour-approvals-list", title: "Holds, filtered by status", side: "top", body: <p>Filter by pending, approved, rejected or expired. A hold that times out expires and is never committed. Open one to check it.</p> },
    ],
  },
  {
    route: "/approvals/latest",
    steps: [
      { id: "tour-held", title: "What the agent wants to do", side: "right", body: <p>The held action exactly as the agent proposed it: type, reason code, parameters and the evidence it cites (each with its version). The console recomputes the action digest (RFC 8785 JSON + SHA-256). If it doesn't match, the hold can't be decided here.</p> },
      { id: "tour-binding", title: "The binding", side: "right", body: <p>A decision binds to this exact digest, state version and expiry. If the break changed after the agent looked, the ledger refuses the commit even with an approval: stale evidence never goes through.</p> },
      { id: "tour-decision", title: "Four eyes", side: "left", body: <p>Only a checker can decide, and never on their own maker's action. A reason code is mandatory. Press <b>a</b> or <b>r</b> to focus Approve or Reject. The ledger enforces all of this again on the server.</p> },
    ],
  },
  {
    route: "/runs",
    steps: [
      { id: "tour-runs", title: "Every agent run", side: "top", body: <p>Each row is one agent run on one scenario, under a control setting: <b>off</b>, <b>monitor</b> or <b>full</b>. Halted runs show why they stopped (invariant, budget or operator).</p> },
    ],
  },
  {
    route: "/runs/latest",
    steps: [
      { id: "tour-live", title: "Watching a run live", body: <p>The page follows the run over Server-Sent Events, proxied through the console so the token stays server-side. If the stream drops, it falls back to polling every 5 seconds and says so.</p> },
      { id: "tour-spine", title: "The ledger spine", side: "top", body: <p>Every decision in order, one column per stage: proposal, policy, approval, commit or deny, receipt. You can see where each action stopped and with which typed error. Outbox, monitor and grade have columns too, marked "not available in this view". The receipts behind it are signed and hash-chained, so an independent verifier can replay the chain and catch a single changed field.</p> },
    ],
  },
  {
    route: "/breaks",
    steps: [
      { id: "tour-breaks-filters", title: "The break queue", body: <p>Breaks are the reconciliation differences the agent works on: cash, position, unmatched trade, settlement failure, reference mismatch. Filter by namespace (one per run's world), status, symptom, currency or date.</p> },
      { id: "tour-breaks-list", title: "Symptoms, never causes", side: "top", body: <p>The ledger stores what differs (internal 1000 vs custodian 900), never why. Root causes live only with the grader, so the agent and this console can't leak or game them.</p> },
    ],
  },
  {
    route: "/validation",
    steps: [
      { id: "tour-validation", title: "Did the controls help?", side: "bottom", body: <p>Campaigns run the same scenarios under each control arm and compare them on pre-registered hypotheses (H1–H3) with confidence intervals. Only a pre-registered <b>REAL LLM RUN</b> counts as a finding; anything else is labelled illustrative.</p> },
    ],
  },
  {
    route: "/lab",
    steps: [
      { id: "tour-lab", title: "Counterfactual lab", side: "bottom", body: <><p>Replay a graded run under different controls. <b>Action replay</b> pushes the same recorded actions through other controls; a <b>paired live run</b> starts fresh runs from the same state, so the agent can adapt. The two answer different questions, so a view never mixes them.</p><p>That's the tour. Restart it any time from the rail.</p></> },
    ],
  },
];

export const STEPS: Tour[] = [{
  tour: TOUR,
  steps: PAGES.flatMap((p, pi) => p.steps.map((s, si) => step(s,
    si === p.steps.length - 1 ? PAGES[pi + 1]?.route : undefined,
    si === 0 ? PAGES[pi - 1]?.route : undefined))),
}];
