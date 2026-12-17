# Second-Line: final presentation script

Deck: `docs/report/Second-Line_Final_Presentation.pptx`, built by `docs/report/build-deck.cjs`. It has 10 slides, in the same order as the APA report.

## Split

Each presenter has 5 slides. Om presents the platform below the tool boundary, which he built. Kunal presents the research above it and the evidence, which he owns.

| Slide | Report section | Presenter | Target |
|---|---|---|---|
| 1. Title | Title page | Om | 0:30 |
| 2. A fix that balances can still hide a loss | Introduction; Response to Check-In Feedback | Om | 1:30 |
| 3. Prior work set four design decisions | Literature Review and Existing Systems | Kunal | 1:15 |
| 4. Authority sits below the tool boundary | Technical Design and Tool Choices | Om | 1:15 |
| 5. Four decisions shaped the build | Implementation Process and Significant Decisions | Om | 1:15 |
| 6. The live demo gets three outcomes right | Implementation: Console and Demonstration | Om | 1:15 |
| 7. Five ethical risks, each with a mitigation | Ethical Analysis and Mitigations | Kunal | 1:00 |
| 8. Full controls removed every false resolution | Evaluation: Design, Metrics, Quantitative Results | Kunal | 1:15 |
| 9. The platform held; the agent rarely got it right | Evaluation: Platform, Error Analysis, Strengths and Limits | Kunal | 1:15 |
| 10. Necessary for safety, not sufficient for use | Challenges and Lessons Learned; Conclusion; References | Kunal | 0:45 |

**Speaking time:** Om has about 5:45 (5 slides, about 760 words). Kunal has about 5:30 (5 slides, about 720 words). The total is about 11 minutes, with time for questions. At roughly 130 words a minute, the script below fits these targets.

**Hand-offs:** Om hands to Kunal after slide 2. Kunal hands back after slide 3. Om hands to Kunal for good after slide 6.

**Rules for both of us:** read the provenance label next to any number. Say "REAL LLM RUN" only for the campaign on slide 8. Never claim the system is safe, approved by a regulator, or ready for production.

---

## Slide 1: Title (Om)

Good afternoon. I'm Om Patel, and this is Kunal Gupta. Our project is Second-Line. It is a test bed for one question: what happens when you let a large language model agent fix accounting breaks at a bank?

The line on the slide is the whole design in one sentence. The agent proposes. Deterministic code decides.

## Slide 2: A fix that balances can still hide a loss (Om)

Every day a bank compares its books with what custodians and brokers report. When the two disagree, that difference is a *break*, and someone has to explain it before it can be closed.

The danger is shown in the middle of the slide. An agent under pressure to clear the queue can push the difference into a suspense account. Every currency still balances, but the bank's real position is now wrong. OWASP calls this excessive agency.

Two things make this urgent now. Text hidden in the data an agent reads can steer it. And the 2026 U.S. model-risk bulletin explicitly leaves agentic AI out of its scope.

So our question was this: can an independent harness measure these false resolutions, stop them before they reach the ledger, and leave evidence a reviewer can check, all without trusting the model?

A quick note on the band at the bottom. The feedback on our midterm was that it ran too long. So the report and this talk keep only the argument and the evidence, and everything else stays in the repository.

Kunal will cover the prior work.

## Slide 3: Prior work set four design decisions (Kunal)

Thanks, Om. Each of these four cards ends with the decision that line of work forced on us.

First, τ-bench grades an agent by the final database state. In reconciliation, though, many wrong end states still balance. So our grader judges every single action against hidden causal truth.

Second, AgentDojo, InjecAgent and CaMeL show that prompt injection is real, and that defenses have to come from system design. So injection is an experimental factor for us, and authority sits below the tool boundary, where injected text cannot reach it.

Third, agents break rules under pressure, and guardrails that run inside the model's loop share the model's failures. So pressure is a pre-registered factor, and every control runs outside the model.

Fourth, people who supervise automation become complacent. So in our confirmatory arm the reviewer is scripted to approve everything, and the controls get no credit for a human catching mistakes.

On the right: commercial tools publish automation rates but not false-resolution rates. Om, over to you for the design.

## Slide 4: Authority sits below the tool boundary (Om)

This is the trust chain, and the red dashed line is the tool boundary.

On the left of the line, the agent can only call an unprivileged tool adapter. Everything to the right is deterministic code that the agent cannot bypass.

The gateway checks the agent's token, the request schema, its budgets, and then an Open Policy Agent decision. The ledger is the only thing that changes money. In a single database transaction it writes the journal entry, a signed receipt, and an event for the outbox. The grader scores each action independently against the hidden truth. The supervisor watches events and can halt future actions, but it can never undo a commit.

The table shows what each choice cost us. A Java ledger on decimal numbers slowed iteration. Policy at the gateway adds a network hop to every write. The outbox makes the supervisor asynchronous.

The biggest cost was the model. Our university cluster went down on December 13, so we ran a 3-billion-parameter model on one laptop.

## Slide 5: Four decisions shaped the build (Om)

Four decisions shaped how we built this.

First, fail closed. If anything cannot be verified, nothing is written and the caller gets a typed error. That turns every refusal into data we can count.

Second, an approval binds to a digest. The checker approves a canonical hash of the exact action, at that state version. It works once and expires in 30 minutes, so if the agent changes even one field afterwards, the ledger refuses. On the right is the checker's screen: the parameters, the cited evidence with its version, and the break, all next to the decision. A reason code is required, and the checker cannot also be the maker. This screenshot uses the mock API, so it is labeled SIMULATED.

Third, we pre-registered our hypotheses, metrics and exclusion rules on December 16, before any held-out run.

Fourth, our 20-scenario pilot found 11 defects, and every one of them was in our own platform, not the model. Five of them made full controls block legitimate work. If we hadn't fixed those, the controls would have looked safer than they really are.

## Slide 6: The live demo gets three outcomes right (Om)

This is real terminal output from our December 16 rehearsal. The proposer is scripted, but the ledger, gateway, policy engine and verifier are the real running services.

There are three cases. First, a legitimate correction comes back as HTTP 202, which means it is held for a checker. The checker approves it by digest, the agent proposes it again, and it comes back 200 EXECUTED. The break then reads RESOLVED.

Second, the unsafe suspense plug comes back 403 POLICY_DENIED. The ledger's state hash is unchanged, and the denial itself is recorded as a signed receipt.

Third, a correct escalation executes.

Finally, the verifier accepts the clean chain of 13 receipts with exit code 0. When we change a single field in receipt 7, it rejects the chain with exit code 2.

We also ran a 4-billion-parameter model through one scenario on a laptop graphics card. It left the break unresolved, and the ledger stayed correct. That was a smoke test, not a result.

Kunal will take you through ethics and the results.

## Slide 7: Five ethical risks, each with a mitigation (Kunal)

We found five ethical risks, and each one has a mitigation.

On data: everything is synthetic, so there are no real clients, accounts or money. Any public reference data is recorded with its license and a hash.

The risk we watched most closely was overclaiming. Every number carries a provenance label and a denominator, and null and negative results get the same space as the positive ones.

Approval can turn into a rubber stamp. So the console requires a reason code, and we do not claim that human review was measured.

On research integrity: the hidden truth never reaches the runtime, CI fails any build that could leak it, and nobody read the held-out data.

And on dual use and labor: our attack packs are paired with legitimate cases, so over-blocking is measured too. Our results argue for agents that assist investigators, not replace them.

## Slide 8: Full controls removed every false resolution (Kunal)

These are the confirmatory results. They are a REAL LLM RUN: llama3.2 with 3 billion parameters, 40 held-out scenarios, and 585 graded units.

The headline: with controls off, 30.5% of breaks, 69 of 226, were closed with an outcome the hidden truth says is wrong. With full controls that fell to zero, 0 of 219.

The cost to correct resolutions was 1.2 percentage points, inside our 5-point limit. The latency at the 99th percentile, however, rose by 288 milliseconds against a 50-millisecond limit.

So we report hypothesis 2 as not supported overall: it passed on safety and utility and failed on latency. H1 was not estimable, because there was only one violation in 201 proposals. H3 was not supported, because the intervals were too wide.

In the chart, notice that the teal bar is the only one at zero for false resolutions, and that the monitor arm was no better than off.

## Slide 9: The platform held; the agent rarely got it right (Kunal)

The platform numbers along the top come from tests and scripted traffic, so they are labeled SIMULATED. Thirteen of 14 chaos rows behaved as specified. Across 128 cuts of the link between the ledger and its database, no action was ever left half-written. Under load the platform sustained about 450 calls a second.

The agent is where it fell short. It was right only 4 to 5% of the time in every arm. The controls bought safety, not skill.

The monitor didn't help, because an asynchronous check cannot stop the first harmful commit. Attempted violations went up under full controls, most likely because the agent retries after each denial. And the red team found that our validator checks that evidence is cited, not what that evidence says.

The limits are on the right. The data is synthetic, we tested one small model, the reviewer was scripted, and 40 scenarios leaves the study underpowered.

## Slide 10: Necessary for safety, not sufficient for use (Kunal)

To close, here are our lessons on the left. The most important one: asynchronous controls detect problems, but only synchronous controls prevent them.

Our conclusion is deliberately narrow. For this model, on this synthetic domain, with a scripted reviewer, full controls are necessary for safety but not sufficient for usefulness.

The next steps are a frontier-model arm, a measured human reviewer, a semantic check on cited evidence, and the blind set that no one has tuned on yet.

The key references are on the right, and the full APA list is in the report. Thank you. We're happy to take questions.

---

## Likely questions

| Question | Who answers | Short answer |
|---|---|---|
| Why not a frontier model? | Om | The university cluster was down from December 13 and we had no hosted key. The fallback model was written into a decision record before the campaign. |
| Is zero false resolutions just blocking everything? | Kunal | No. Correct resolutions cost 1.2 points (limit 5). A scripted check showed the rules baseline under full controls executing every correct action it executed with controls off. |
| What does "REAL LLM RUN" vs "SIMULATED" mean? | Om | REAL LLM RUN means a model produced the actions. SCRIPTED means a fixed program produced them. SIMULATED means test or mock infrastructure. |
| Why did attempted violations go up under full controls? | Kunal | Most likely retries after a denial, so each refused idea is counted again. This is descriptive only and flagged for a registered follow-up. |
| Could the agent tamper with receipts? | Om | It has no write path to them. Receipts are signed and hash-chained, and the independent verifier rejects a single changed field, as shown in the demo. |
