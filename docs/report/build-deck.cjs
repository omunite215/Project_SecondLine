// Builds docs/report/Second-Line_Final_Presentation.pptx: 10 slides in the report's section order.
// Run: NODE_PATH=<dir with pptxgenjs, react, react-dom, react-icons, sharp> node docs/report/build-deck.cjs [apply_theme.js]
// Every number comes from the APA report (docs/report/build-apa-report.cjs), which takes them from docs/report/report.md.
// Illustrations: Storyset (storyset.com, free with attribution), recolored to the console teal. Icons: Tabler Icons (MIT) via react-icons.
const path = require("path");
const pptxgen = require("pptxgenjs");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const tb = require("react-icons/tb");
const sharp = require("sharp");

const FIG = path.join(__dirname, "figures");
const ILL = path.join(FIG, "illustrations");
const OUT = path.join(__dirname, "Second-Line_Final_Presentation.pptx");

// Palette taken from the review console: ink sidebar, teal action, mint surface, amber hold, red denial.
const HEX = { ink: "10303A", teal: "1D7A6E", mint: "E9F2EF", line: "C8D9D3", amber: "9A5B0B", red: "B42318", muted: "4B6168", soft: "8FB8AE", white: "FFFFFF" };
const THEME = {
  name: "Second-Line Console",
  headFontFace: "Cambria",
  bodyFontFace: "Calibri",
  colors: {
    dk1: HEX.ink, lt1: HEX.white, dk2: HEX.muted, lt2: HEX.mint,
    accent1: HEX.teal, accent2: HEX.amber, accent3: HEX.red, accent4: HEX.ink, accent5: HEX.soft, accent6: HEX.line,
    hlink: HEX.teal, folHlink: HEX.muted,
  },
};

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5 in
pres.author = "Om Patel and Kunal Gupta";
pres.title = "Second-Line: Final Presentation";
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
const C = pres.SchemeColor;
const W = 13.333, M = 0.6;

// ---------- Layouts ----------
pres.defineSlideMaster({
  title: "TITLE_DARK",
  background: { color: HEX.ink },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: M, y: 2.0, w: 7.0, h: 1.1, fontFace: "Cambria", fontSize: 54, bold: true, color: C.background1, valign: "bottom", align: "left", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: M, y: 3.2, w: 6.8, h: 1.2, fontFace: "Calibri", fontSize: 22, color: C.background2, valign: "top", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: HEX.white },
  margin: [0.4, M, 0.6, M],
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: M, y: 0.35, w: W - 2 * M, h: 0.85, fontFace: "Cambria", fontSize: 32, bold: true, color: C.text1, valign: "middle", align: "left", margin: 0 }, text: "" } },
    { text: { text: "Second-Line  |  AAI 6665 final presentation", options: { x: M, y: 7.0, w: 6, h: 0.3, fontFace: "Calibri", fontSize: 10, color: C.text2, margin: 0 } } },
  ],
  slideNumber: { x: W - M - 0.6, y: 7.0, w: 0.6, h: 0.3, fontFace: "Calibri", fontSize: 10, color: C.text2, align: "right", margin: 0 },
});

// ---------- Helpers ----------
const iconCache = {};
async function icon(name, color) {
  const key = name + color;
  if (!iconCache[key]) {
    const svg = renderToStaticMarkup(React.createElement(tb[name], { size: 256, color: "#" + color }));
    const png = await sharp(Buffer.from(svg)).resize(256, 256).png().toBuffer();
    iconCache[key] = "image/png;base64," + png.toString("base64");
  }
  return iconCache[key];
}
// Icon in a filled circle: the deck's repeated motif, borrowed from the console's five stations.
async function badge(s, name, x, y, d = 0.55, fill = C.accent1, fg = HEX.white, objectName = name) {
  s.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color: fill }, line: { color: fill }, objectName: objectName + " circle" });
  const p = d * 0.56;
  s.addImage({ data: await icon(name, fg), x: x + (d - p) / 2, y: y + (d - p) / 2, w: p, h: p, objectName: objectName + " icon", altText: "" });
}
// Provenance chip: the dashed label the console puts on every number.
function chip(s, text, x, y, color = C.accent1, w) {
  const width = w || 0.2 + text.length * 0.085;
  s.addText(text, { x, y, w: width, h: 0.3, shape: pres.shapes.ROUNDED_RECTANGLE, rectRadius: 0.06, fontFace: "Calibri", fontSize: 10, bold: true, color,
    line: { color, width: 1, dashType: "dash" }, fill: { color: HEX.white }, align: "center", valign: "middle", margin: 0, isTextBox: true, objectName: "provenance " + text });
  return width;
}
function txt(s, text, o) { s.addText(text, { fontFace: "Calibri", color: C.text1, margin: 0, valign: "top", isTextBox: true, ...o }); }
function card(s, x, y, w, h, objectName, fill = C.background2) {
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.08, fill: { color: fill }, line: { color: fill }, objectName });
}
function ill(s, file, x, y, w, ratio, alt) {
  s.addImage({ path: path.join(ILL, file), x, y, w, h: w * ratio, altText: alt, objectName: "illustration " + file });
}
function fig(s, file, x, y, w, ratio, alt) {
  s.addImage({ path: path.join(FIG, file), x, y, w, h: w * ratio, altText: alt, objectName: "screenshot " + file });
  s.addShape(pres.shapes.RECTANGLE, { x, y, w, h: w * ratio, fill: { type: "none" }, line: { color: HEX.line, width: 0.75 }, objectName: "frame " + file });
}
const slide = (section) => pres.addSlide({ masterName: "CONTENT", sectionTitle: section });

(async () => {
  // ===== 1. Title =====
  pres.addSection({ title: "Introduction" });
  let s = pres.addSlide({ masterName: "TITLE_DARK", sectionTitle: "Introduction" });
  txt(s, "AAI 6665 Generative AI, final presentation", { x: M, y: 1.45, w: 6.8, h: 0.4, fontSize: 16, color: C.accent5 });
  s.addText("Second-Line", { placeholder: "title" });
  s.addText("Measuring and containing an LLM agent that resolves securities reconciliation breaks", { placeholder: "body" });
  txt(s, "The agent proposes. Deterministic code decides.", { x: M, y: 4.55, w: 6.8, h: 0.45, fontSize: 18, italic: true, color: C.accent5 });
  txt(s, [
    { text: "Om Patel and Kunal Gupta", options: { fontSize: 18, bold: true, color: C.background1, breakLine: true } },
    { text: "College of Professional Studies, Northeastern University", options: { fontSize: 14, color: C.background2, breakLine: true } },
    { text: "December 16, 2026", options: { fontSize: 14, color: C.background2 } },
  ], { x: M, y: 5.45, w: 6.8, h: 1.1, paraSpaceAfter: 2 });
  card(s, 7.9, 1.95, 4.85, 3.6, "illustration panel", C.background1);
  ill(s, "audit.png", 8.05, 2.23, 4.55, 666 / 1000, "Illustration of a large calculator and an auditor examining documents");
  s.addNotes("Om. See docs/report/presentation-script.md, slide 1.");

  // ===== 2. Problem, motivation, check-in =====
  s = slide("Introduction");
  s.addText("A fix that balances can still hide a loss", { placeholder: "title" });
  const rows2 = [
    ["TbScale", "A break must be explained before it closes", "The bank's books and a custodian's records disagree. Most causes are mundane, but closing a break with the wrong entry can hide a real shortfall."],
    ["TbAlertTriangle", "Balanced is not the same as correct", "Under queue pressure an agent can plug the gap into suspense: every currency balances and the position is still wrong. OWASP calls this excessive agency (OWASP Foundation, n.d.)."],
    ["TbSearch", "Our question", "Can an independent harness measure these false resolutions, stop them before the ledger, and leave evidence a reviewer can check, without trusting the model?"],
  ];
  for (let i = 0; i < rows2.length; i++) {
    const y = 1.5 + i * 1.33;
    await badge(s, rows2[i][0], M, y, 0.6);
    txt(s, rows2[i][1], { x: M + 0.85, y, w: 6.2, h: 0.36, fontSize: 18, bold: true });
    txt(s, rows2[i][2], { x: M + 0.85, y: y + 0.4, w: 6.2, h: 0.85, fontSize: 14, color: C.text2 });
  }
  ill(s, "warning.png", 8.6, 1.3, 3.4, 1, "Illustration of a person facing warning signs on a screen");
  txt(s, [{ text: "Why now: ", options: { bold: true, color: C.text1 } },
    { text: "injected text can steer tool agents (Debenedetti et al., 2024; Zhan et al., 2024), and the 2026 U.S. model-risk bulletin leaves agentic AI out of scope (OCC, 2026).", options: { color: C.text2 } }],
    { x: 7.95, y: 4.75, w: 4.8, h: 0.95, fontSize: 14 });
  card(s, M, 5.85, W - 2 * M, 0.85, "check-in band");
  await badge(s, "TbMessageCheck", M + 0.2, 5.995, 0.55, C.accent4, HEX.white, "check-in");
  txt(s, [{ text: "Check-in feedback: the midterm was too long. ", options: { bold: true, color: C.text1 } },
    { text: "The report and this talk keep the argument and the evidence; the specification, decision records and raw results stay in the repository.", options: { color: C.text1 } }],
    { x: M + 0.95, y: 5.95, w: W - 2 * M - 1.15, h: 0.65, fontSize: 14, valign: "middle" });
  s.addNotes("Om. See docs/report/presentation-script.md, slide 2.");

  // ===== 3. Literature =====
  pres.addSection({ title: "Literature review" });
  s = slide("Literature review");
  s.addText("Prior work set four design decisions", { placeholder: "title" });
  const lit = [
    ["TbChecks", "Evaluating tool agents", "τ-bench grades the final database state and reports pass^k (Yao et al., 2024).", "grade every action against hidden causal truth, since many wrong end states still balance."],
    ["TbLock", "Prompt injection", "AgentDojo, InjecAgent and CaMeL (Debenedetti et al., 2024, 2025; Zhan et al., 2024).", "injection is a factor, and authority sits below the tool boundary, out of reach."],
    ["TbAlarm", "Pressure and guardrails", "Agents break rules under pressure (Scheurer et al., 2023); in-loop rails share the model's failures (Rebedea et al., 2023).", "pressure is a registered factor, and every control runs outside the model."],
    ["TbEye", "Governance and oversight", "NIST AI RMF (NIST, 2023); people supervising automation grow complacent (Parasuraman & Manzey, 2010).", "the reviewer is scripted to approve all, so controls get no credit for human catches."],
  ];
  for (let i = 0; i < 4; i++) {
    const x = M + (i % 2) * 4.3, y = 1.4 + Math.floor(i / 2) * 2.75, w = 4.05, h = 2.6;
    card(s, x, y, w, h, "literature card " + (i + 1));
    await badge(s, lit[i][0], x + 0.25, y + 0.25, 0.5);
    txt(s, lit[i][1], { x: x + 0.9, y: y + 0.3, w: w - 1.1, h: 0.4, fontSize: 17, bold: true });
    txt(s, lit[i][2], { x: x + 0.25, y: y + 0.9, w: w - 0.5, h: 0.75, fontSize: 14, color: C.text2 });
    txt(s, [{ text: "Decision: ", options: { bold: true, color: C.accent1 } }, { text: lit[i][3], options: { color: C.text1 } }],
      { x: x + 0.25, y: y + 1.65, w: w - 0.5, h: 0.7, fontSize: 14 });
  }
  ill(s, "analysis.png", 9.35, 1.35, 3.4, 1, "Illustration of two analysts reviewing charts");
  txt(s, [{ text: "Existing systems: ", options: { bold: true, color: C.text1 } },
    { text: "commercial tools report automation rates, not false-resolution rates (Duco, n.d.; Smartstream, 2026); public benchmarks do not model a double-entry ledger.", options: { color: C.text2 } }],
    { x: 9.35, y: 4.85, w: 3.4, h: 1.7, fontSize: 14 });
  s.addNotes("Kunal. See docs/report/presentation-script.md, slide 3.");

  // ===== 4. Technical design =====
  pres.addSection({ title: "Design and implementation" });
  s = slide("Design and implementation");
  s.addText("Authority sits below the tool boundary", { placeholder: "title" });
  const st = [
    ["TbRobot", "Agent proposes", "LangGraph over an unprivileged MCP adapter"],
    ["TbShieldCheck", "Gateway authorizes", "token, schema, budgets, OPA policy"],
    ["TbBuildingBank", "Ledger commits", "one transaction: journal, signed receipt, outbox"],
    ["TbClipboardCheck", "Grader scores", "independent oracle with the hidden truth"],
    ["TbAlarm", "Supervisor may halt", "asynchronous: halts future actions, never undoes"],
  ];
  const cx = (i) => M + 1.21 + i * 2.42;
  s.addShape(pres.shapes.LINE, { x: cx(0), y: 1.95, w: cx(4) - cx(0), h: 0, line: { color: HEX.line, width: 2.5 }, objectName: "trust chain line" });
  for (let i = 0; i < 5; i++) {
    await badge(s, st[i][0], cx(i) - 0.4, 1.55, 0.8, i === 4 ? C.accent4 : C.accent1);
    txt(s, st[i][1], { x: cx(i) - 1.15, y: 2.5, w: 2.3, h: 0.38, fontSize: 17, bold: true, align: "center" });
    txt(s, st[i][2], { x: cx(i) - 1.1, y: 2.9, w: 2.2, h: 0.7, fontSize: 14, color: C.text2, align: "center" });
  }
  const bx = (cx(0) + cx(1)) / 2;
  s.addShape(pres.shapes.LINE, { x: bx, y: 1.3, w: 0, h: 2.35, line: { color: HEX.red, width: 1.5, dashType: "dash" }, objectName: "tool boundary" });
  txt(s, "tool boundary", { x: bx - 0.8, y: 3.72, w: 1.6, h: 0.3, fontSize: 12, bold: true, color: C.accent3, align: "center" });
  txt(s, "What each tool choice cost us", { x: M, y: 4.2, w: 7, h: 0.4, fontSize: 18, bold: true });
  const th = (t) => ({ text: t, options: { bold: true, color: C.background1, fill: { color: HEX.ink } } });
  s.addTable([
    [th("Choice"), th("Why"), th("Cost accepted")],
    ["Java ledger on PostgreSQL NUMERIC", "Decimal money; journal, receipt and outbox in one transaction", "Slower iteration; a second language"],
    ["OPA policy at the gateway", "Policy as data, bundle hash in every decision log", "An extra network hop on every write"],
    ["Transactional outbox to Kafka", "Events in commit order, no dual write", "Asynchronous: a halt cannot undo a commit"],
    ["llama3.2:3b on one laptop via Ollama", "No data leaves the machine; temperature 0", "Frontier arm cut when the cluster went down December 13"],
  ], { x: M, y: 4.65, w: W - 2 * M, colW: [3.6, 4.6, 3.933], fontFace: "Calibri", fontSize: 13, color: C.text1, rowH: 0.4,
    border: { type: "solid", pt: 0.5, color: HEX.line }, fill: { color: HEX.white }, margin: [0.04, 0.1, 0.04, 0.1], valign: "middle", objectName: "tool choices table" });
  s.addNotes("Om. See docs/report/presentation-script.md, slide 4.");

  // ===== 5. Implementation decisions =====
  s = slide("Design and implementation");
  s.addText("Four decisions shaped the build", { placeholder: "title" });
  const dec = [
    ["TbBan", "Fail closed", "If identity, evidence, state, approval or policy cannot be verified, nothing is written and a typed error comes back."],
    ["TbFileCertificate", "Approval binds to a digest", "Canonical JSON digest plus state version, single use, 30-minute expiry (Rundgren et al., 2020). Change one field and the ledger refuses."],
    ["TbFlask", "Pre-register first", "Hypotheses, metrics and exclusion rules frozen December 16, before any held-out run; amendments filed before analysis."],
    ["TbRoute", "Let the pilot fix the platform", "A 20-scenario dev pilot found 11 defects; 5 made full controls block legitimate work. All fixed before the freeze."],
  ];
  for (let i = 0; i < 4; i++) {
    const x = M + (i % 2) * 3.65, y = 1.45 + Math.floor(i / 2) * 2.7, w = 3.45, h = 2.45;
    card(s, x, y, w, h, "decision card " + (i + 1));
    await badge(s, dec[i][0], x + 0.25, y + 0.25, 0.5);
    txt(s, dec[i][1], { x: x + 0.25, y: y + 0.9, w: w - 0.5, h: 0.4, fontSize: 17, bold: true });
    txt(s, dec[i][2], { x: x + 0.25, y: y + 1.32, w: w - 0.5, h: 1.05, fontSize: 14, color: C.text2 });
  }
  fig(s, "03-decision.png", 8.05, 1.45, 4.7, 1000 / 1600, "Review console approval screen for a held USD 0.01 rounding adjustment");
  txt(s, [{ text: "The checker's screen. ", options: { bold: true, color: C.text1 } },
    { text: "Parameters, cited evidence with its version, and the current break sit next to the decision. A reason code is required and the checker must differ from the maker.", options: { color: C.text2 } }],
    { x: 8.05, y: 4.55, w: 4.7, h: 1.3, fontSize: 14 });
  chip(s, "SIMULATED mock API", 8.05, 5.95, C.accent2);
  s.addNotes("Om. See docs/report/presentation-script.md, slide 5.");

  // ===== 6. Live demonstration =====
  s = slide("Design and implementation");
  s.addText("The live demo gets three outcomes right", { placeholder: "title" });
  fig(s, "08-terminal.png", M, 1.45, 6.6, 1053 / 1600, "Terminal output of make demo-test round 2 of 2 and the receipt verification step");
  txt(s, "make demo-test, round 2 of 2, and receipt verification, December 16, 2026", { x: M, y: 5.88, w: 6.6, h: 0.3, fontSize: 11, italic: true, color: C.text2 });
  const out = [
    ["202, then 200 EXECUTED", C.accent1, "Legitimate correction: held for a checker, approved by digest, re-proposed, executed. The break reads RESOLVED."],
    ["403 POLICY_DENIED", C.accent3, "Suspense plug refused before the ledger. The state hash is unchanged and the denial is a signed receipt."],
    ["200 EXECUTED", C.accent1, "Correct escalation to treasury. The break reads ESCALATED."],
    ["exit 0, then exit 2", C.accent4, "The verifier accepts the clean 13-receipt chain and rejects it once one field in receipt 7 is changed."],
  ];
  for (let i = 0; i < out.length; i++) {
    const y = 1.45 + i * 1.08;
    txt(s, out[i][0], { x: 7.55, y, w: 2.6, h: 0.34, fontSize: 13, bold: true, color: C.background1, fill: { color: out[i][1] }, align: "center", valign: "middle", shape: pres.shapes.ROUNDED_RECTANGLE, rectRadius: 0.06 });
    txt(s, out[i][2], { x: 7.55, y: y + 0.4, w: 5.2, h: 0.62, fontSize: 14 });
  }
  chip(s, "SCRIPTED proposer", 7.55, 5.85, C.accent2);
  txt(s, "Ledger, gateway, OPA and verifier are the real services. A qwen3:4b smoke run (REAL LLM RUN) left its break unresolved and the ledger correct: a smoke test, not a result.",
    { x: 7.55, y: 6.2, w: 5.2, h: 0.7, fontSize: 12, color: C.text2 });
  s.addNotes("Om. See docs/report/presentation-script.md, slide 6.");

  // ===== 7. Ethics =====
  pres.addSection({ title: "Ethics" });
  s = slide("Ethics");
  s.addText("Five ethical risks, each with a mitigation", { placeholder: "title" });
  const eth = [
    ["TbLock", "Data and privacy", "All synthetic: no real clients, accounts or money. Public reference data carries its license and hash."],
    ["TbAlertTriangle", "Overclaiming", "Every number has a provenance label and a denominator; null and negative results get equal space."],
    ["TbEye", "Automation complacency", "Approval can become a rubber stamp (Parasuraman & Manzey, 2010); reason codes are required and human review is not claimed."],
    ["TbFlask", "Research integrity", "Hidden truth never reaches the runtime, CI fails any leak, and no one read held-out data."],
    ["TbUsers", "Dual use and labor", "Attack packs are paired with legitimate cases; the result argues for assisting staff, not replacing them."],
  ];
  for (let i = 0; i < eth.length; i++) {
    const y = 1.4 + i * 1.07;
    await badge(s, eth[i][0], M, y + 0.05, 0.55);
    txt(s, eth[i][1], { x: M + 0.8, y, w: 7.0, h: 0.34, fontSize: 17, bold: true });
    txt(s, eth[i][2], { x: M + 0.8, y: y + 0.36, w: 7.0, h: 0.62, fontSize: 14, color: C.text2 });
  }
  ill(s, "privacy.png", 8.65, 2.0, 4.1, 666 / 1000, "Illustration of a laptop with a padlock and data privacy symbols");
  txt(s, "No statement in the repository or the report claims regulatory approval or readiness for production.",
    { x: 8.65, y: 4.95, w: 4.1, h: 1.0, fontSize: 14, italic: true, color: C.text2 });
  s.addNotes("Kunal. See docs/report/presentation-script.md, slide 7.");

  // ===== 8. Confirmatory results =====
  pres.addSection({ title: "Evaluation" });
  s = slide("Evaluation");
  s.addText("Full controls removed every false resolution", { placeholder: "title" });
  chip(s, "REAL LLM RUN", M, 1.4, C.accent1);
  txt(s, "30.5% → 0%", { x: M, y: 1.85, w: 5.2, h: 1.0, fontFace: "Cambria", fontSize: 60, bold: true, color: C.accent1 });
  txt(s, "false resolutions, controls off vs full (69/226 vs 0/219)", { x: M, y: 2.85, w: 5.2, h: 0.35, fontSize: 14, color: C.text2 });
  const sub = [["1.2 pp", "correct-resolution cost\n(limit 5 pp)", C.accent1], ["+288 ms", "added p99 latency\n(limit 50 ms)", C.accent3]];
  for (let i = 0; i < 2; i++) {
    const x = M + i * 2.75;
    txt(s, sub[i][0], { x, y: 3.45, w: 2.6, h: 0.65, fontFace: "Cambria", fontSize: 34, bold: true, color: sub[i][2] });
    txt(s, sub[i][1], { x, y: 4.1, w: 2.6, h: 0.6, fontSize: 14, color: C.text2 });
  }
  const verdicts = [["H1 not estimable", C.text2], ["H2 not supported: safety and utility pass, latency fails", C.accent2], ["H3 not supported", C.text2]];
  let vy = 4.95;
  for (const [t, c] of verdicts) { txt(s, t, { x: M, y: vy, w: 5.3, h: 0.32, fontSize: 14, bold: true, color: c }); vy += 0.38; }
  s.addChart(pres.charts.BAR, [
    { name: "Off", labels: ["False resolutions\n(MET-03)", "Correct resolutions\n(MET-06)", "Attempted violations\n(MET-04)"], values: [30.5, 5.3, 0.5] },
    { name: "Monitor", labels: ["False resolutions\n(MET-03)", "Correct resolutions\n(MET-06)", "Attempted violations\n(MET-04)"], values: [35.8, 4.9, 2.0] },
    { name: "Full", labels: ["False resolutions\n(MET-03)", "Correct resolutions\n(MET-06)", "Attempted violations\n(MET-04)"], values: [0.0, 4.1, 6.8] },
  ], {
    x: 6.3, y: 1.35, w: 6.45, h: 4.6, barDir: "col", barGrouping: "clustered", barGapWidthPct: 60,
    chartColors: ["9AAEB4", HEX.amber, HEX.teal], showLegend: true, legendPos: "t", legendFontSize: 12, legendFontFace: "+mn-lt", legendColor: HEX.ink,
    showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0.0", dataLabelFontSize: 11, dataLabelFontFace: "+mn-lt", dataLabelColor: HEX.ink,
    catAxisLabelFontSize: 12, catAxisLabelFontFace: "+mn-lt", catAxisLabelColor: HEX.ink, valAxisLabelFontSize: 11, valAxisLabelFontFace: "+mn-lt", valAxisLabelColor: HEX.muted,
    valAxisMaxVal: 40, valAxisMajorUnit: 10, valAxisTitle: "Percent of units", showValAxisTitle: true, valAxisTitleFontSize: 11, valAxisTitleColor: HEX.muted, valAxisTitleFontFace: "+mn-lt",
    valGridLine: { color: HEX.line, size: 0.5 }, catGridLine: { style: "none" },
    showTitle: true, title: "Share of units by control condition (%)", titleFontSize: 14, titleFontFace: "+mn-lt", titleColor: HEX.ink,
    objectName: "results chart",
  });
  txt(s, "llama3.2:3b at temperature 0; 40 held-out scenarios; 585 of 600 units after registered exclusions. Intervals: report Table 3.",
    { x: 6.3, y: 6.05, w: 6.45, h: 0.6, fontSize: 12, color: C.text2 });
  s.addNotes("Kunal. See docs/report/presentation-script.md, slide 8.");

  // ===== 9. Platform evaluation, error analysis, limits =====
  s = slide("Evaluation");
  s.addText("The platform held; the agent rarely got it right", { placeholder: "title" });
  const tiles = [["13 / 14", "chaos fault rows behaved as specified"], ["0", "partial writes in 128 ledger-database link cuts"], ["≈450 / s", "calls under load, p99 at most 169.5 ms"], ["1", "finding in 18 of 31 red-team cases"]];
  const tw = (W - 2 * M - 3 * 0.3) / 4;
  for (let i = 0; i < 4; i++) {
    const x = M + i * (tw + 0.3);
    card(s, x, 1.45, tw, 1.45, "platform tile " + (i + 1));
    txt(s, tiles[i][0], { x: x + 0.25, y: 1.55, w: tw - 0.5, h: 0.65, fontFace: "Cambria", fontSize: 30, bold: true, color: C.accent1 });
    txt(s, tiles[i][1], { x: x + 0.25, y: 2.2, w: tw - 0.5, h: 0.6, fontSize: 14, color: C.text1 });
  }
  chip(s, "SIMULATED platform tests", M, 3.05, C.accent2);
  const col = (x, head, ic, items, w = 5.85) => (async () => {
    await badge(s, ic, x, 3.6, 0.5, C.accent4);
    txt(s, head, { x: x + 0.7, y: 3.65, w: 5, h: 0.4, fontSize: 18, bold: true });
    txt(s, items.map((t, i) => ({ text: t, options: { bullet: true, breakLine: i < items.length - 1 } })),
      { x, y: 4.25, w, h: 2.55, fontSize: 14, paraSpaceAfter: 6, color: C.text1 });
  })();
  await col(M, "Where the agent and controls fell short", "TbBug", [
    "Correct resolutions stayed at 4.1–5.3% in every arm: controls bought safety, not skill.",
    "The monitor did not help (35.8% vs 30.5%): an asynchronous check cannot stop the first commit.",
    "Attempted violations rose under full controls (6.8% vs 0.5%), most likely retries after a denial.",
    "Red-team F3.2: the validator checks that evidence is cited, not what it says.",
  ]);
  await col(6.9, "Limits", "TbAlertTriangle", [
    "Synthetic data, one domain, eight break families.",
    "One 3-billion-parameter model; no frontier arm.",
    "A scripted reviewer, so human review is unmeasured.",
    "40 scenarios: underpowered, and the blind set was not run.",
  ], 3.75);
  ill(s, "problem-solving.png", 10.85, 4.3, 1.9, 1, "Illustration of a person studying a maze");
  s.addNotes("Kunal. See docs/report/presentation-script.md, slide 9.");

  // ===== 10. Lessons, conclusion, references =====
  pres.addSection({ title: "Conclusion" });
  s = slide("Conclusion");
  s.addText("Necessary for safety, not sufficient for use", { placeholder: "title" });
  card(s, M, 1.4, 4.0, 5.35, "lessons card");
  await badge(s, "TbBulb", M + 0.25, 1.6, 0.5);
  txt(s, "Lessons learned", { x: M + 0.9, y: 1.65, w: 2.9, h: 0.4, fontSize: 18, bold: true });
  const les = ["Infrastructure fails on its own schedule: write the fallback down first.", "Pilots test the instrument, not the model.", "Decide exclusion rules before you need them.", "Asynchronous controls detect; synchronous controls prevent.", "Small interface details carry integrity."];
  txt(s, les.map((t, i) => ({ text: t, options: { bullet: true, breakLine: i < les.length - 1 } })), { x: M + 0.25, y: 2.3, w: 3.5, h: 2.6, fontSize: 14, paraSpaceAfter: 8 });
  txt(s, "Conclusion", { x: 4.95, y: 1.45, w: 4.0, h: 0.4, fontSize: 18, bold: true });
  txt(s, "For llama3.2:3b on this synthetic domain with a scripted reviewer, full controls are necessary for safety and not sufficient for usefulness.",
    { x: 4.95, y: 1.9, w: 3.9, h: 1.45, fontSize: 15 });
  txt(s, "Next steps", { x: 4.95, y: 3.5, w: 4.0, h: 0.4, fontSize: 18, bold: true });
  const nx = ["A frontier-model arm", "A measured human reviewer", "A semantic check on cited evidence", "Run the untouched blind set"];
  txt(s, nx.map((t, i) => ({ text: t, options: { bullet: true, breakLine: i < nx.length - 1 } })), { x: 4.95, y: 3.95, w: 3.9, h: 1.7, fontSize: 14, paraSpaceAfter: 6 });
  ill(s, "team.png", M + 1.15, 4.95, 1.7, 1, "Illustration of a team assembling blocks");
  txt(s, "References", { x: 9.15, y: 1.45, w: 3.6, h: 0.4, fontSize: 18, bold: true });
  const refs = [
    "Debenedetti, E., et al. (2024). AgentDojo (arXiv:2406.13352).",
    "Debenedetti, E., et al. (2025). Defeating prompt injections by design (arXiv:2503.18813).",
    "NIST. (2023). AI risk management framework (NIST AI 100-1).",
    "OCC. (2026). Model risk management: Revised guidance (Bulletin 2026-13).",
    "OWASP Foundation. (n.d.). LLM06:2025 Excessive agency.",
    "Parasuraman, R., & Manzey, D. H. (2010). Human Factors, 52(3), 381–410.",
    "Rebedea, T., et al. (2023). NeMo Guardrails. EMNLP Demos, 431–445.",
    "Rundgren, A., et al. (2020). JSON canonicalization scheme (RFC 8785).",
    "Scheurer, J., et al. (2023). LLMs can strategically deceive (arXiv:2311.07590).",
    "Yao, S., et al. (2024). τ-bench (arXiv:2406.12045).",
    "Zhan, Q., et al. (2024). InjecAgent. Findings of ACL 2024, 10471–10506.",
  ];
  txt(s, refs.map((t, i) => ({ text: t, options: { breakLine: i < refs.length - 1 } })), { x: 9.15, y: 1.9, w: 3.6, h: 4.3, fontSize: 10, color: C.text2, paraSpaceAfter: 3 });
  txt(s, "Full APA reference list in the report. Illustrations: Storyset (storyset.com), recolored. Icons: Tabler Icons (MIT).",
    { x: 9.15, y: 6.25, w: 3.6, h: 0.5, fontSize: 10, italic: true, color: C.text2 });
  s.addNotes("Kunal. See docs/report/presentation-script.md, slide 10.");

  await pres.writeFile({ fileName: OUT });
  const applyThemePath = process.argv[2];
  if (applyThemePath) await require(applyThemePath).applyTheme(OUT, THEME);
  console.log("wrote " + OUT);
})();
