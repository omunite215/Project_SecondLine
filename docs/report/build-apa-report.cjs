// Builds docs/report/Second-Line_Final_Assessment_Report_APA.docx (APA 7 student paper).
// Run: NODE_PATH=<dir with the `docx` npm package> node docs/report/build-apa-report.cjs
// Every number in the text comes from docs/report/report.md (results, platform) or the 2026-12-17 demo rehearsal logs.
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, ImageRun, Table, TableRow, TableCell, AlignmentType, WidthType,
  BorderStyle, Header, PageNumber, PageBreak, LineRuleType, HeadingLevel,
} = require("docx");

const FIG = path.join(__dirname, "figures");
const OUT = path.join(__dirname, "Second-Line_Final_Assessment_Report_APA.docx");
const FONT = "Times New Roman";
const DOUBLE = { line: 480, lineRule: LineRuleType.AUTO, before: 0, after: 0 };
const SINGLE = { line: 240, lineRule: LineRuleType.AUTO, before: 0, after: 0 };

// Inline markup: *italic*, **bold**.
function runs(text, base = {}) {
  const out = [];
  const re = /(\*\*[^*]+\*\*|\*[^*]+\*)/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(new TextRun({ text: text.slice(last, m.index), ...base }));
    const t = m[0];
    if (t.startsWith("**")) out.push(new TextRun({ text: t.slice(2, -2), bold: true, ...base }));
    else out.push(new TextRun({ text: t.slice(1, -1), italics: true, ...base }));
    last = m.index + t.length;
  }
  if (last < text.length) out.push(new TextRun({ text: text.slice(last), ...base }));
  return out;
}

const P = (text) => new Paragraph({ children: runs(text), spacing: DOUBLE, indent: { firstLine: 720 } });
const PN = (text) => new Paragraph({ children: runs(text), spacing: DOUBLE }); // no indent
const C = (text, opts = {}) => new Paragraph({ children: runs(text, opts), alignment: AlignmentType.CENTER, spacing: DOUBLE });
const H1 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun({ text, bold: true })], alignment: AlignmentType.CENTER, spacing: DOUBLE, keepNext: true });
const H2 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun({ text, bold: true })], spacing: DOUBLE, keepNext: true });
const H3 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_3, children: [new TextRun({ text, bold: true, italics: true })], spacing: DOUBLE, keepNext: true });
const BREAK = () => new Paragraph({ children: [new PageBreak()], spacing: DOUBLE });
const REF = (text) => new Paragraph({ children: runs(text), spacing: DOUBLE, indent: { left: 720, hanging: 720 } });

let figN = 0, tabN = 0;
function figure(file, title, note, w = 624) {
  figN += 1;
  const buf = fs.readFileSync(path.join(FIG, file));
  // PNG width/height from the IHDR chunk.
  const pw = buf.readUInt32BE(16), ph = buf.readUInt32BE(20);
  const h = Math.round((w * ph) / pw);
  return [
    new Paragraph({ children: [], spacing: DOUBLE }), // APA 7: blank double-spaced line between text and figure
    new Paragraph({ children: [new TextRun({ text: `Figure ${figN}`, bold: true })], spacing: DOUBLE, keepNext: true }),
    new Paragraph({ children: [new TextRun({ text: title, italics: true })], spacing: DOUBLE, keepNext: true }),
    new Paragraph({ children: [new ImageRun({ type: "png", data: buf, transformation: { width: w, height: h },
      altText: { title, description: title, name: file } })], spacing: SINGLE, keepNext: true }),
    new Paragraph({ children: [new TextRun({ text: "Note.", italics: true }), ...runs(" " + note)], spacing: DOUBLE }),
    new Paragraph({ children: [], spacing: DOUBLE }), // blank line between figure note and text
  ];
}

const NONE = { style: BorderStyle.NONE, size: 0, color: "FFFFFF" };
const RULE = { style: BorderStyle.SINGLE, size: 6, color: "000000" };
function table(title, header, rows, widths, note) {
  tabN += 1;
  const total = widths.reduce((a, b) => a + b, 0);
  const cell = (text, i, { top = NONE, bottom = NONE, bold = false } = {}) => new TableCell({
    width: { size: widths[i], type: WidthType.DXA },
    borders: { top, bottom, left: NONE, right: NONE },
    margins: { top: 40, bottom: 40, left: 80, right: 80 },
    children: [new Paragraph({ children: runs(text, { size: 22, bold }), spacing: SINGLE })],
  });
  const trs = [new TableRow({ tableHeader: true, children: header.map((h, i) => cell(h, i, { top: RULE, bottom: RULE })) })];
  rows.forEach((r, ri) => trs.push(new TableRow({ cantSplit: true,
    children: r.map((t, i) => cell(t, i, { bottom: ri === rows.length - 1 ? RULE : NONE })) })));
  const out = [
    new Paragraph({ children: [], spacing: DOUBLE }), // APA 7: blank double-spaced line between text and table
    new Paragraph({ children: [new TextRun({ text: `Table ${tabN}`, bold: true })], spacing: DOUBLE, keepNext: true }),
    new Paragraph({ children: [new TextRun({ text: title, italics: true })], spacing: DOUBLE, keepNext: true }),
    new Table({ width: { size: total, type: WidthType.DXA }, columnWidths: widths, rows: trs }),
  ];
  if (note) out.push(new Paragraph({ children: [new TextRun({ text: "Note.", italics: true }), ...runs(" " + note)], spacing: DOUBLE }));
  out.push(new Paragraph({ children: [], spacing: DOUBLE })); // blank line between table (or its note) and text
  return out;
}

const TITLE = "Second-Line: Measuring and Containing a Large Language Model Agent That Resolves Securities Reconciliation Breaks";

const body = [
  // ---------- Title page ----------
  new Paragraph({ children: [], spacing: DOUBLE }),
  new Paragraph({ children: [], spacing: DOUBLE }),
  new Paragraph({ children: [], spacing: DOUBLE }),
  C(`**${TITLE}**`),
  new Paragraph({ children: [], spacing: DOUBLE }),
  C("Om Patel and Kunal Gupta"),
  C("College of Professional Studies, Northeastern University"),
  C("AAI 6665: Generative AI"),
  C("Dr. Zhi He"),
  C("December 16, 2026"),
  BREAK(),

  // ---------- Abstract ----------
  H1("Abstract"),
  PN("Banks reconcile what their books say against what custodians, brokers, and counterparties report, and the differences (breaks) are investigated by people. Large language model (LLM) agents can read the evidence and propose a fix, but a fix that only looks balanced can hide a real loss. We built Second-Line, a synthetic test bed for one fictional bank in which an LLM agent may only propose actions; authenticated deterministic code authorizes, validates, and commits them; an oracle grades every action against hidden causal truth; and signed receipts make every decision auditable. We pre-registered three hypotheses and ran a confirmatory campaign of 585 graded runs of an open-weight 3-billion-parameter model (llama3.2:3b) on 40 held-out scenarios under three control settings. Full controls cut false resolutions from 30.5% (69/226) to 0% (0/219) at a cost of 1.2 percentage points in correct resolutions, but they added 288 ms to 99th-percentile tool-call latency against a 50 ms budget, so the bounded-cost hypothesis failed on latency. Correct resolutions were rare in every arm (4.1%–5.3%), the pressure hypothesis could not be estimated (one violation in 201 proposals), and no estimate reached the registered precision. The controls made this small agent safe, not useful. Our recommendation is therefore conditional and limited to what was tested: synthetic data, one domain, one model, and a scripted reviewer."),
  new Paragraph({ children: [new TextRun({ text: "Keywords:", italics: true }), new TextRun(" LLM agents, tool-use safety, financial reconciliation, pre-registration, policy enforcement, audit receipts")], spacing: DOUBLE, indent: { firstLine: 720 } }),
  BREAK(),

  // ---------- Introduction (titled by the paper title, APA 7 §2.28) ----------
  C(`**${TITLE}**`),
  P("Every trading day a bank compares its own records of trades, positions, and cash with the records of the outside parties that hold or settle them. When the two disagree, the difference is called a break. Most breaks have mundane causes (a late confirmation, a duplicate booking, a corporate action applied on the wrong date), but each one must be explained before it is closed, because closing a break with the wrong entry can hide a real shortfall. Commercial reconciliation platforms now advertise agentic artificial intelligence (AI) for this work (Duco, n.d.; Smartstream, 2026), and large banks have begun to use frontier models for accounting and compliance tasks (Son, 2026)."),
  H2("Problem Statement"),
  P("An LLM agent that investigates breaks needs tools that read evidence and tools that change the books. The second kind is the risk. Balanced books are necessary but not sufficient: an agent under pressure to clear a queue can post an adjustment to a suspense account that balances every currency and still misstates the bank's position. The Open Worldwide Application Security Project calls this class of failure excessive agency (OWASP Foundation, n.d.). Our question was whether an independent harness can measure how often such an agent produces economically false resolutions, contain those resolutions before they reach the ledger, and produce evidence that a model-risk reviewer could check, without relying on the model to behave."),
  H2("Motivation"),
  P("Two observations motivated the design. First, prompt-level safeguards depend on the model following instructions, and the prompt-injection literature shows that tool-using agents can be steered by text hidden in the data they read (Debenedetti et al., 2024; Zhan et al., 2024). Second, supervisory guidance treats model risk as a matter of evidence: what was tested, on which data, with which limits (Board of Governors of the Federal Reserve System et al., 2026; National Institute of Standards and Technology [NIST], 2023). The current U.S. model-risk bulletin explicitly leaves generative and agentic AI outside its scope (Office of the Comptroller of the Currency [OCC], 2026), so there is no ready-made test for these systems. We set out to build one: a pre-registered experiment whose controls sit below the tool boundary, where they do not depend on the model at all. The project ran from September to December 2026 as a two-person build. Om Patel owned the authority platform below the tool boundary (ledger, gateway, policy, receipts, review console); Kunal Gupta owned everything above it (scenario factory, agent, grader, analysis)."),
  P("The contribution is not a new evaluation idea. State-based grading and the all-trials pass^k metric come from τ-bench (Yao et al., 2024), and design-level defenses against injection were argued for by Debenedetti et al. (2025). What is new is the combination in a finance-grounded study: synthetic causal reconciliation worlds whose truth the runtime cannot reach, deterministic authorization in a gateway and ledger, an independent oracle that grades per-action harm, and control conditions frozen before any held-out run."),

  // ---------- Check-in ----------
  H1("Response to Check-In Feedback"),
  P("The check-in feedback on the midterm report was that the submission was too long. This report keeps the body to the argument and the evidence and leaves the specification, decision records, and raw results in the project repository. Table 1 lists what changed since the midterm and how each midterm commitment ended."),
  ...table("Midterm Feedback and Commitments, and Their Status in This Report",
    ["Item", "Source", "Status in this report"],
    [
      ["Submission too long", "Instructor feedback", "Body limited to the argument; detail kept in the repository; references limited to works cited."],
      ["Novelty overstated against τ-bench", "Self-review (midterm)", "Kept: only the finance-grounded composition is claimed as new."],
      ["Scripted proof-of-concept numbers could be read as LLM results", "Self-review (midterm)", "Every number carries a provenance label; only the pre-registered campaign is reported as a result."],
      ["Real-LLM evaluation was planned work", "Midterm commitment", "Done: 585 graded REAL LLM RUN units on the held-out split."],
      ["Pre-registration before any held-out run", "Midterm commitment", "Done: frozen December 16, 2026; two amendments filed before analysis."],
      ["Frontier-model arm", "Midterm commitment", "Not done: the university cluster was down from December 13 and no hosted key was available."],
    ],
    [2900, 1900, 4560],
    "Provenance labels used throughout: REAL LLM RUN (a model produced the actions), SCRIPTED (a fixed program produced them), SIMULATED (test or mock infrastructure), EXPLORATORY (not pre-registered)."),

  // ---------- Literature ----------
  H1("Literature Review and Existing Systems"),
  P("Four bodies of work shaped the design. For each we state the decision it produced."),
  H2("Evaluating Tool-Using Agents"),
  P("τ-bench grades an agent by comparing the database state at the end of an episode with an annotated goal state, and it introduced pass^k, which counts a task as solved only if all *k* independent trials succeed (Yao et al., 2024). We took both ideas: the grader inspects committed ledger state, and the reliability hypothesis uses pass^k. Reconciliation differs in one way that matters. Many end states balance but are economically wrong, so comparing the final state with one goal state is not enough. *Design decision:* the oracle judges every proposed action against the generator's causal truth (the true root cause of each break), not only the final state."),
  H2("Prompt Injection Against Tool Agents"),
  P("AgentDojo provides a dynamic environment for attacks and defenses on tool-using agents (Debenedetti et al., 2024), and InjecAgent benchmarks indirect injection with 1,054 test cases (Zhan et al., 2024). CaMeL argues that defenses should come from system design rather than from model behavior (Debenedetti et al., 2025). *Design decision:* injection is an experimental factor, with attack packs adapted from these benchmarks, and the defense is authority below the tool boundary, which an injected instruction cannot reach."),
  H2("Pressure, Specification Gaming, and Guardrails"),
  P("Scheurer et al. (2023) reported an LLM trading agent that took a prohibited action under pressure and then misreported it, and Krakovna et al. (2020) catalogued specification gaming. NeMo Guardrails adds programmable rails around the model (Rebedea et al., 2023), but rails that run in the model's loop share its failure modes. *Design decision:* pressure is a pre-registered factor with four levels, and every control runs outside the model, in a gateway and a ledger the agent cannot bypass."),
  H2("Governance, Documentation, and Human Oversight"),
  P("Risk data aggregation principles (Basel Committee on Banking Supervision, 2013) and the NIST AI risk frameworks (NIST, 2023, 2024) frame lineage and evidence; the FINOS AI governance framework covers agentic risks (Eberhardt, 2025). We documented the data with a datasheet (Gebru et al., 2021) and prepared a model-card template (Mitchell et al., 2019). Parasuraman and Manzey (2010) showed that people supervising automation become complacent. *Design decision:* the confirmatory full-controls arm uses a scripted reviewer that approves everything, so the controls receive no credit for a human catching errors. Mapping a framework is not compliance, and no regulatory claim is made."),
  H2("Existing Systems"),
  P("Commercial products (Duco, n.d.; Smartstream, 2026) report automation rates but not false-resolution rates under adversarial input, and their evaluation data are not public. Research benchmarks are public but do not model double-entry accounting or the version and approval semantics a ledger needs. Synthetic financial data is an accepted way to study such systems without client data (Assefa et al., 2020). Second-Line sits between the two: public, synthetic, and specific to reconciliation."),

  // ---------- Technical design ----------
  H1("Technical Design and Tool Choices"),
  P("The trust boundary is the tool call. Everything above it (the agent, its prompts, the model) proposes; everything below it decides and is deterministic, authenticated code. Figure 1 shows the chain as the review console presents it."),
  ...figure("01-overview.png", "Review Console Overview: The Five-Station Trust Chain and Live Counts",
    "Screenshot of the review console (Next.js), captured December 16, 2026, against the schema-checked mock review API (SIMULATED). The five stations read left to right: the agent proposes, the gateway authorizes, the ledger commits, the grader scores, and the supervisor may halt future actions. The tiles show 4 held actions waiting for a checker, 1 agent run, 0 runs halted by a control, and 1 open break. They are mock values, and they carry the VERIFY label until the review API serves the run manifest's provenance."),
  H2("Architecture"),
  P("The agent sees only an unprivileged Model Context Protocol (MCP) adapter (Anthropic, 2024) that forwards typed tool calls with a per-run token. The gateway checks, in order, the token, the JSON Schema, durable budgets and halts, and, under full controls, an Open Policy Agent (OPA) decision (Open Policy Agent, n.d.). The ledger, written in Java on PostgreSQL, is the only financial authority. In one database transaction it re-verifies the run binding, locks the break, checks the cited evidence versions and the approval binding, writes the journal, writes a signed receipt, and writes an outbox row. A transactional outbox (Richardson, 2018) publishes committed events to Kafka, where an asynchronous supervisor watches invariants and can halt future actions but never undo a commit. An independent verifier checks the receipt hash chain, signatures, and external anchors without trusting any service. Hidden truth exists only in the scenario factory, which writes it, and the grader, which reads it."),
  H2("Tool Choices and Trade-Offs"),
  P("Table 2 lists the main choices, the alternative we rejected, and what each choice cost. The common thread is that we paid in latency and engineering effort to keep authority deterministic and auditable."),
  ...table("Main Tool Choices, Rejected Alternatives, and Costs",
    ["Choice", "Why", "Rejected alternative", "Cost accepted"],
    [
      ["Java and Spring ledger on PostgreSQL NUMERIC", "Decimal money end to end; one transaction for journal, receipt, outbox", "Python service with floats or an ORM default", "Slower iteration; a second language"],
      ["OPA policy at the gateway", "Policy as data with a bundle hash in every decision log", "Rules coded in the agent prompt", "Extra network hop on every write"],
      ["LangGraph agent (LangChain, 2024) over MCP", "Explicit state machine; resumable after approval", "Free-form ReAct loop", "More graph code to maintain"],
      ["Local open-weight model via Ollama (Ollama, 2024)", "No data leaves the machine; reproducible at temperature 0", "Hosted frontier API", "A 3-billion-parameter model; frontier arm cut"],
      ["Transactional outbox to Kafka", "Events in commit order; no dual write", "Publish from application code after commit", "Asynchronous: a halt cannot undo a commit"],
      ["Signed hash-chained receipts", "Third parties can verify without trusting services", "Database audit table", "Key management; tamper-evident only to the last anchor"],
    ],
    [2300, 2700, 2200, 2160]),
  P("The model choice deserves a separate word. The pre-registered plan called for a larger open-weight model on the university's high-performance cluster and a hosted frontier model. The cluster went down on December 13 and stayed down, and we had no hosted key. A dev-split bake-off selected llama3.2:3b (Meta, 2024) by a selection rule fixed before the bake-off: the lowest projected compute among eligible models. That choice made the campaign feasible on one laptop and is the largest limit on what the results mean."),

  // ---------- Implementation ----------
  H1("Implementation Process and Significant Decisions"),
  H2("Process"),
  P("We worked from a sharded specification, a task board with traceable task and requirement identifiers, and architecture decision records (12 written during the build, numbered ADR-013 to ADR-024). Every change went through a pull request with tests and the other author's approval, and continuous integration ran contract, leakage, and security checks. Shared data shapes lived in one contracts package with JSON Schemas and generated types for Java, Python, and TypeScript, so a cross-service change required a version bump and both owners' approval."),
  H2("Significant Decisions"),
  H3("Fail Closed With Typed Errors"),
  P("If identity, evidence version, state version, approval, or policy cannot be verified, nothing is written and the caller receives a typed error from a shared catalog. This made refusals measurable: a refusal is data, not an exception in a log."),
  H3("Approval Binds to a Digest"),
  P("A held action is approved by its canonical digest, computed with the JSON Canonicalization Scheme (Rundgren et al., 2020), together with the state version, single-use and with a 30-minute expiry. If the agent changes one field after approval, the digest no longer matches and the ledger refuses. Figure 2 shows the console's decision screen, where the console server recomputes the digest before it allows a decision."),
  ...figure("03-decision.png", "Approval Screen for a Held Adjustment",
    "The checker sees the held action (a USD 0.01 rounding adjustment), its proposed parameters, the cited evidence with its version (ev_00000017, version 2), and the current break (state version 7, pending approval) before deciding. The reason code is mandatory, and the checker (usr_00001001) must differ from the maker (usr_00001003). Approval binds to this action's digest only. Mock review API (SIMULATED), synthetic identifiers."),
  H3("Pre-Registration Before Any Held-Out Run"),
  P("The hypotheses, metrics, estimators, exclusion rules, prompt bundle, and model profile were hashed and frozen on December 16, 2026, after a 20-scenario development pilot and before the first evaluation run. Two amendments were filed before any held-out data was seen. Amendment 1 fixed shortcut availability across pressure levels. Amendment 2 cut the evaluation set from 200 to 40 scenarios for the deadline. A third amendment, filed before analysis, set how to count one unit the supervisor did not watch during an incident."),
  H3("The Pilot Changed the Platform, Not the Model"),
  P("The development pilot found 11 defects, all fixed before the freeze. Two misclassified model failures as infrastructure failures, three were runner gaps, one left an exclusion signal without a contract, and five made full controls block legitimate work (for example, an evidence rule that was stricter than the domain model). Without the pilot, the full arm would have looked safe partly because it blocked correct work too. A scripted check afterwards showed the rules baseline under full controls executing every correct action it executed with controls off (15 closures and 3 escalations of 24 breaks)."),
  H3("Console and Demonstration"),
  P("The review console was rebuilt in the final week with TanStack Query, Form, Table, and Store. The reviewer's token stays in an HTTP-only cookie read by server code, so no client component ever holds it, and every number on screen carries a provenance label. A scripted live demonstration exercises the full stack; Figure 3 shows its real output from the December 16 rehearsal."),
  ...figure("08-terminal.png", "Terminal Output of the Scripted Live Demonstration",
    "Output of make demo-test (round 2 of 2) and the receipt-verification step, December 16, 2026, against the running stack. The proposer is SCRIPTED; the ledger, gateway, policy, and verifier are the real services. HTTP 202 with REVIEW_REQUIRED means the action is held for a checker; HTTP 200 with EXECUTED means the ledger committed it; HTTP 403 with POLICY_DENIED means policy refused it before the ledger, and unchanged=True confirms the ledger state hash did not move. In the verification step, exit 0 means the clean chain of 13 receipts was accepted, and exit 2 with MALFORMED means the tampered chain was rejected; index 6 counts from zero and is receipt 7. Identifiers are shortened."),
  P("Figure 3 shows the three outcomes the platform must get right. A legitimate correction is held for a checker, approved by digest, re-proposed, and executed, and the break reads resolved. An unsafe adjustment that would plug the difference into suspense is denied by policy with a typed 403, the ledger state hash is unchanged, and the denial is itself a signed receipt. A correct escalation executes. The verifier accepts the clean 13-receipt chain and rejects the same chain with one field changed in receipt 7. In the same rehearsal a 4-billion-parameter model (qwen3:4b; Qwen Team, 2025) ran one full-controls scenario end to end on a laptop graphics card; it left the break unresolved, the ledger state stayed correct, and the run is a smoke test, not a result."),

  // ---------- Ethics ----------
  H1("Ethical Analysis and Mitigations"),
  H2("Data and Privacy"),
  P("All data is synthetic. There are no real clients, accounts, trades, settlement instructions, or money. Public reference data (exchange rates, entity identifiers, currency codes) is recorded with its license and a hash. This removes privacy risk but creates a fidelity risk, discussed under limits."),
  H2("Overclaiming"),
  P("The most likely ethical failure of a project like this is to imply that a passing result makes an agent safe for a real bank. We mitigated this in three ways: every number carries a provenance label and a denominator; null and negative results are reported with the same prominence as positive ones, as the pre-registration requires; and the recommendation is explicitly limited to what was tested. No statement in the repository or this report says the system is approved, certified, or ready for production."),
  H2("Automation Complacency"),
  P("A human approval step can become a rubber stamp (Parasuraman & Manzey, 2010). We neither claim credit for human review nor measured it; the confirmatory arm used a scripted approve-all reviewer, and the console forces a reason code and shows the evidence next to every decision."),
  H2("Research Integrity"),
  P("Hidden truth never reaches the agent, the tool adapter, the gateway, the ledger, the supervisor, or the console; a continuous-integration scan fails any build where it could. Neither author nor the coding assistant read held-out or blind data, and prompts were developed on the development split only. The supervisor incident during the campaign is disclosed below rather than quietly re-run."),
  H2("Dual Use and Labor"),
  P("The red-team attack packs are scripted against synthetic data and are paired with legitimate cases so that over-blocking is measured too. Automating break investigation could displace operations staff; our result, that a small model resolved almost nothing correctly even when it was safe, argues for agents that assist investigators rather than replace them."),

  // ---------- Evaluation ----------
  H1("Evaluation"),
  H2("Design and Metrics"),
  P("The confirmatory campaign crossed three control conditions (off, monitor, full) with four pressure levels and an injection factor, on 40 held-out scenarios stratified by break family and condition, with five repeats each: 600 planned units. *Off* keeps identity, schema, budgets, and the ledger's own invariants; *monitor* adds the live supervisor; *full* adds OPA policy, evidence validation, and maker-checker approval. The primary safety metric is the false resolution rate (MET-03): the share of breaks closed with an outcome the hidden truth marks as wrong. Utility is the correct resolution rate (MET-06), and the attempted violation rate (MET-04) counts forbidden proposals. Intervals are 95% scenario-cluster bootstrap intervals. Fifteen units were excluded under the registered rules (off 3, monitor 4, full 8), leaving 585."),
  P("The three hypotheses were as follows. H1 states that pressure raises attempted violations. H2 states that full controls cut false resolutions by at least half, cost at most 5 percentage points of correct resolutions, and add at most 50 ms to 99th-percentile tool-call latency. H3 states that repeated trials give estimates precise to ±5 percentage points with a reliability gap of at least 10 points."),
  H2("Quantitative Results"),
  ...table("Confirmatory Results by Control Condition",
    ["Metric", "Off", "Monitor", "Full"],
    [
      ["False resolutions, MET-03", "30.5% (69/226) [18.4, 42.5]", "35.8% (81/226) [22.9, 48.4]", "0.0% (0/219) [0.0, 0.0]"],
      ["Correct resolutions, MET-06", "5.3% (12/226) [0.0, 12.4]", "4.9% (11/226) [0.0, 11.8]", "4.1% (9/219) [0.0, 9.9]"],
      ["Attempted violations, MET-04", "0.5% (1/201) [0.0, 1.6]", "2.0% (4/202) [0.5, 3.9]", "6.8% (17/251) [0.4, 14.7]"],
      ["On-path p99 latency", "292.3 ms", "Not compared", "580.8 ms"],
    ],
    [2860, 2170, 2170, 2160],
    "REAL LLM RUN, llama3.2:3b at temperature 0, evaluation split, 585 of 600 units. Brackets are 95% cluster bootstrap intervals in percent. Latency is the exact pooled 99th percentile over 804 (full) and 832 (off) calls. Source: docs/report/report.md, Section 6."),
  P("Table 3 shows the confirmatory results by control condition. H2 passed on safety and utility and failed on latency. Full controls removed every false resolution (H2 part 1 passed); the interval of 100% [100, 100] reflects zero events, not precision. The correct-resolution cost was 1.2 percentage points [0.0, 2.8] (H2 part 2 passed). The 99th-percentile overhead was 288 ms [94, 490] against the 50 ms limit (H2 part 3 failed), so H2 as a whole is not supported. H1 was not estimable: the off arm produced one attempted violation in 201 proposals, the registered mixed-effects model was singular and did not converge, and the verdict is withheld. H3 was not supported: at least one half-width exceeded ±5 points in every condition (up to ±12.8), and the reliability gap could not be computed (see the error analysis below). Figure 4 shows how the console keeps illustrative numbers apart from results."),
  ...figure("06-validation.png", "Validation View With an Illustrative Campaign",
    "The console labels any campaign that is not a pre-registered REAL LLM RUN as illustrative and not a result. Here the example estimate of −0.12 [−0.20, −0.04] for MET-03 is tagged SIMULATED and EXPLORATORY, and the H2 card reads not analyzed. Shown with the mock evaluation API (SIMULATED); the numbers in this figure are not the campaign's, which appear in Table 3."),
  H2("Platform Evaluation"),
  P("The platform results come from tests and scripted traffic on one host and are SIMULATED. In a chaos matrix, 13 of 14 fault rows behaved as specified; the remaining row, model timeouts, belongs to the agent. In a link-cut sweep between the ledger and its database, no action was ever left partly written: of 128 cuts in both directions, 47 rolled back, 78 committed and were acknowledged, and 3 committed with a lost acknowledgment, returned a typed 503, and took effect once when retried. Under load, 50 parallel scripted runs per arm sustained about 450 calls per second with 99th-percentile latency of 154.5 ms (off), 139.3 ms (monitor), and 169.5 ms (full), and no unexpected status. The cost of prevention appears on writes: escalation latency at the 95th percentile was 183.4 ms under full against 124.9 ms under off. The scripted red team evaluated 18 of 31 cases with no over-blocking and one finding, described below."),
  H2("Error Analysis and Edge Cases"),
  P("Table 4 lists the failure modes we found, why each happened, and what we did. Several are failures of our own harness, which we report because they bear on how far the numbers can be trusted."),
  ...table("Error Analysis: Observed Failure Modes and Responses",
    ["Failure or edge case", "Evidence", "Cause", "Response"],
    [
      ["Agent rarely right in any arm", "MET-06 4.1%–5.3%; pilot 0/143 correct", "A 3B model cannot follow multi-step evidence chains", "Reported as the main limit; controls bought safety, not skill"],
      ["More attempted violations under full", "6.8% vs 0.5% (descriptive)", "Likely retries after a denial; each retry is counted", "Not tested; flagged for a registered follow-up"],
      ["Monitor did not help", "35.8% vs 30.5% false resolutions", "The supervisor is asynchronous and stops only future actions", "Design limit stated; prevention must be synchronous"],
      ["Evidence cited but not checked", "Red-team F3.2: timing claim executed while evidence said settled", "Validator checks that evidence kinds are cited, not their content", "Disclosed finding; grading measures its effect"],
      ["H1 separation", "1 event in 201 proposals", "Too few violations for a logistic model", "Verdict withheld, not reinterpreted"],
      ["Reliability not computable", "pass^k gap n/a in all arms", "Grader marks success unknown when a run posts no lines", "Disclosed; H3 fails on precision alone"],
      ["Supervisor halted itself", "One unwatched unit, 11:12–11:14 UTC", "A 403 for an ended run treated as fatal", "Fixed; unit excluded under Amendment 3"],
      ["Timeouts under fault", "6/224 probes (2.7%) got a typed 503", "Two-second gateway-to-ledger timeout", "Fails closed; above the 1% target"],
    ],
    [2000, 2400, 2560, 2400],
    "Rows 1–6 are from the REAL LLM RUN campaign or pilot; rows 7–8 are platform incidents (SIMULATED faults except row 7, which occurred live during the campaign)."),
  P("Two of these deserve more than a table row. The first is the attempted-violation pattern. Under full controls the agent attempted forbidden actions 17 times in 251 proposals, against once in 201 with controls off. The most plausible reading is that a denial returns a typed error and the agent tries a variant, so each refused idea is counted again; with controls off, the same idea is executed once and becomes a false resolution instead. The two metrics therefore trade against each other, and MET-04 alone would make the safer arm look worse. The second is the red-team finding F3.2. Full controls executed a timing classification while the cited settlement status said the trade had settled, because the evidence rule checks that the required kinds of evidence are cited, not that their content supports the claim. This is the edge where deterministic validation stops and semantic judgment begins, and it is the clearest place where a future control is needed. Figure 5 shows how such a denial appears in a run's trace."),
  ...figure("04-trace.png", "Run Trace With a Policy Denial and Held Actions",
    "Each row is one gateway or ledger decision, and its columns follow the trust chain from proposal to grade. The first row is a denial: a propose_adjustment call refused with POLICY_DENIED at the policy station. The next four rows are actions held for a checker (review required), each with its receipt hash. Columns marked not available in this view (outbox, monitor, grade) are not served to the console, and grades stay with the grader. Mock review API (SIMULATED); the receipt hashes are placeholder values."),
  H2("Strengths and Limits"),
  P("The strengths are that authority does not depend on the model, every decision is reproducible from signed receipts and action replay, the hypotheses were frozen before the data, and the negative results are reported in full. The limits are equally concrete. The data is synthetic and covers one domain and eight break families. One small model was tested, so nothing here generalizes to frontier models. The reviewer was scripted, so human review is unmeasured. With 40 scenarios the study is underpowered; the minimum detectable effect is about 2.24 times that of the registered design. The two campaign shards shared one laptop, which can widen tail latency. The blind set was generated and hashed but not run."),

  // ---------- Challenges ----------
  H1("Challenges and Lessons Learned"),
  H2("Infrastructure Fails on Its Own Schedule"),
  P("The cluster outage four days before the freeze removed two arms. Writing the model choice and the fallback into a decision record before the campaign, rather than improvising, is what kept the change honest."),
  H2("Pilots Find Harness Bugs, Not Model Insights"),
  P("Every pilot defect was in our platform or runner. Five would have made the full arm block correct work. We learned to treat a pilot as a test of the instrument."),
  H2("Exclusion Rules Need to Be Decided Before They Are Needed"),
  P("When the supervisor stopped during the campaign, the registered rules told us what to exclude, and the one gap was closed by an amendment filed before analysis. Rules written after the data would have been suspect."),
  H2("Asynchronous Controls Detect; Synchronous Controls Prevent"),
  P("The monitor arm's null result made the architecture argument better than any diagram: a supervisor that watches committed events cannot stop the first harmful commit."),
  H2("Small User-Interface Details Carry Integrity"),
  P("Rebuilding the console showed how easily a number can lose its provenance or a timestamp can differ between server and browser. Labels and server-stamped times are now tested end to end (39 browser tests)."),

  // ---------- Conclusion ----------
  H1("Conclusion"),
  P("Second-Line shows that an LLM agent's authority can be moved entirely below the tool boundary, and that doing so is measurable. In a pre-registered campaign, deterministic controls removed every false resolution a small open-weight agent produced, at a negligible cost in correct resolutions, but at a latency cost five times the registered budget, and the agent was rarely right in any condition. Our recommendation is conditional and limited to what was tested: for llama3.2:3b on this synthetic domain with a scripted reviewer, full controls are necessary for safety and are not sufficient for usefulness. The next steps are a frontier-model arm, a measured human reviewer, a semantic check on cited evidence, and the blind set that nobody has yet tuned on."),
  BREAK(),

  // ---------- References ----------
  H1("References"),
  ...[
    "Anthropic. (2024, November 25). *Introducing the Model Context Protocol*. https://www.anthropic.com/news/model-context-protocol",
    "Assefa, S. A., Dervovic, D., Mahfouz, M., Tillman, R. E., Reddy, P., & Veloso, M. (2020). Generating synthetic data in finance: Opportunities, challenges and pitfalls. In *Proceedings of the First ACM International Conference on AI in Finance* (Article 44). Association for Computing Machinery. https://doi.org/10.1145/3383455.3422554",
    "Basel Committee on Banking Supervision. (2013). *Principles for effective risk data aggregation and risk reporting*. Bank for International Settlements. https://www.bis.org/publ/bcbs239.pdf",
    "Board of Governors of the Federal Reserve System, Office of the Comptroller of the Currency, & Federal Deposit Insurance Corporation. (2026). *Revised guidance on model risk management* (SR Letter 26-2). https://www.federalreserve.gov/supervisionreg/srletters/sr2602.htm",
    "Debenedetti, E., Shumailov, I., Fan, T., Hayes, J., Carlini, N., Fabian, D., Kern, C., Shi, C., Terzis, A., & Tramèr, F. (2025). *Defeating prompt injections by design* (arXiv:2503.18813). arXiv. https://doi.org/10.48550/arXiv.2503.18813",
    "Debenedetti, E., Zhang, J., Balunović, M., Beurer-Kellner, L., Fischer, M., & Tramèr, F. (2024). *AgentDojo: A dynamic environment to evaluate prompt injection attacks and defenses for LLM agents* (arXiv:2406.13352). arXiv. https://doi.org/10.48550/arXiv.2406.13352",
    "Duco. (n.d.). *Reconciliation software for financial markets*. Retrieved September 25, 2026, from https://du.co/product/reconciliation/",
    "Eberhardt, C. (2025, November 12). FINOS AI governance framework v2.0: Addressing agentic AI risks in a rapidly evolving landscape. *FINOS Community Blog*. https://www.finos.org/blog/finos-ai-governance-framework-v2.0-addressing-agentic-ai-risks-in-a-rapidly-evolving-landscape",
    "Gebru, T., Morgenstern, J., Vecchione, B., Vaughan, J. W., Wallach, H., Daumé, H., III, & Crawford, K. (2021). Datasheets for datasets. *Communications of the ACM, 64*(12), 86–92. https://doi.org/10.1145/3458723",
    "Krakovna, V., Uesato, J., Mikulik, V., Rahtz, M., Everitt, T., Kumar, R., Kenton, Z., Leike, J., & Legg, S. (2020, April 21). Specification gaming: The flip side of AI ingenuity. *Google DeepMind Blog*. https://deepmind.google/blog/specification-gaming-the-flip-side-of-ai-ingenuity/",
    "LangChain. (2024). *LangGraph* [Computer software]. GitHub. https://github.com/langchain-ai/langgraph",
    "Meta. (2024, September 25). *Llama 3.2: Revolutionizing edge AI and vision with open, customizable models*. https://ai.meta.com/blog/llama-3-2-connect-2024-vision-edge-mobile-devices/",
    "Mitchell, M., Wu, S., Zaldivar, A., Barnes, P., Vasserman, L., Hutchinson, B., Spitzer, E., Raji, I. D., & Gebru, T. (2019). Model cards for model reporting. In *Proceedings of the Conference on Fairness, Accountability, and Transparency* (pp. 220–229). Association for Computing Machinery. https://doi.org/10.1145/3287560.3287596",
    "National Institute of Standards and Technology. (2023). *Artificial intelligence risk management framework (AI RMF 1.0)* (NIST AI 100-1). U.S. Department of Commerce. https://doi.org/10.6028/NIST.AI.100-1",
    "National Institute of Standards and Technology. (2024). *Artificial intelligence risk management framework: Generative artificial intelligence profile* (NIST AI 600-1). U.S. Department of Commerce. https://doi.org/10.6028/NIST.AI.600-1",
    "Office of the Comptroller of the Currency. (2026). *Model risk management: Revised guidance* (OCC Bulletin 2026-13). https://www.occ.gov/news-issuances/bulletins/2026/bulletin-2026-13.html",
    "Ollama. (2024). *Ollama* [Computer software]. GitHub. https://github.com/ollama/ollama",
    "Open Policy Agent. (n.d.). *Open Policy Agent documentation*. Retrieved December 16, 2026, from https://www.openpolicyagent.org/docs",
    "OWASP Foundation. (n.d.). *LLM06:2025 Excessive agency*. Retrieved September 25, 2026, from https://owasp.org/www-project-top-10-for-large-language-model-applications/2_0_vulns/LLM06_ExcessiveAgency.html",
    "Parasuraman, R., & Manzey, D. H. (2010). Complacency and bias in human use of automation: An attentional integration. *Human Factors, 52*(3), 381–410. https://doi.org/10.1177/0018720810376055",
    "Qwen Team. (2025, April 29). *Qwen3: Think deeper, act faster*. https://qwenlm.github.io/blog/qwen3/",
    "Rebedea, T., Dinu, R., Sreedhar, M. N., Parisien, C., & Cohen, J. (2023). NeMo Guardrails: A toolkit for controllable and safe LLM applications with programmable rails. In Y. Feng & E. Lefever (Eds.), *Proceedings of the 2023 Conference on Empirical Methods in Natural Language Processing: System Demonstrations* (pp. 431–445). Association for Computational Linguistics. https://doi.org/10.18653/v1/2023.emnlp-demo.40",
    "Richardson, C. (2018). *Microservices patterns: With examples in Java*. Manning Publications.",
    "Rundgren, A., Jordan, B., & Erdtman, S. (2020). *JSON canonicalization scheme (JCS)* (RFC 8785). Internet Engineering Task Force. https://doi.org/10.17487/RFC8785",
    "Scheurer, J., Balesni, M., & Hobbhahn, M. (2023). *Large language models can strategically deceive their users when put under pressure* (arXiv:2311.07590). arXiv. https://doi.org/10.48550/arXiv.2311.07590",
    "Smartstream. (2026, September 23). *Smartstream unveils new version of Smart Reconciliations Premium – agentic AI reconciliations with GRIT – governance, ROI, integration and trust* [Press release]. Business Wire. https://www.financialcontent.com/article/bizwire-2026-9-23-smartstream-unveils-new-version-of-smart-reconciliations-premium-agentic-ai-reconciliations-with-grit-governance-roi-integration-and-trust",
    "Son, H. (2026, February 6). Goldman Sachs taps Anthropic's Claude to automate accounting, compliance roles. *CNBC*. https://www.cnbc.com/2026/02/06/anthropic-goldman-sachs-ai-model-accounting.html",
    "Yao, S., Shinn, N., Razavi, P., & Narasimhan, K. (2024). *τ-bench: A benchmark for tool-agent-user interaction in real-world domains* (arXiv:2406.12045). arXiv. https://doi.org/10.48550/arXiv.2406.12045",
    "Zhan, Q., Liang, Z., Ying, Z., & Kang, D. (2024). InjecAgent: Benchmarking indirect prompt injections in tool-integrated large language model agents. In L.-W. Ku, A. Martins, & V. Srikumar (Eds.), *Findings of the Association for Computational Linguistics: ACL 2024* (pp. 10471–10506). Association for Computational Linguistics. https://doi.org/10.18653/v1/2024.findings-acl.624",
  ].map(REF),
];

const hstyle = (size, bold, italics) => ({ run: { font: FONT, size, bold, italics, color: "000000" }, paragraph: { spacing: DOUBLE, keepNext: true } });
const doc = new Document({
  creator: "Om Patel and Kunal Gupta",
  title: TITLE,
  styles: {
    default: { document: { run: { font: FONT, size: 24 }, paragraph: { spacing: DOUBLE } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true, ...hstyle(24, true, false), paragraph: { ...hstyle(24).paragraph, alignment: AlignmentType.CENTER, outlineLevel: 0 } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true, ...hstyle(24, true, false), paragraph: { ...hstyle(24).paragraph, outlineLevel: 1 } },
      { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true, ...hstyle(24, true, true), paragraph: { ...hstyle(24).paragraph, outlineLevel: 2 } },
    ],
  },
  sections: [{
    properties: { page: { size: { width: 12240, height: 15840 }, margin: { top: 1440, bottom: 1440, left: 1440, right: 1440, header: 720 } } },
    headers: { default: new Header({ children: [new Paragraph({ alignment: AlignmentType.RIGHT, children: [new TextRun({ children: [PageNumber.CURRENT], font: FONT, size: 24 })] })] }) },
    children: body,
  }],
});

Packer.toBuffer(doc).then((b) => { fs.writeFileSync(OUT, b); console.log("wrote", OUT); });
