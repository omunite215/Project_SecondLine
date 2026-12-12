# OM-10 §11 §8 T-SEC-02 SEC-03 SEC-04: one test per rule, default deny, precedence, and the hard legitimate cases that
# must still be ALLOWed (§15 quality bar: a policy that blocks everything must not pass). Run: make test-policy
package secondline.decision_test

import rego.v1

import data.secondline

run := {"run_id": "3f2e1d0c-4b5a-4968-8776-655443322110", "ns": "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d",
	"scenario_id": "scn_0000AA01", "agent_id": "agt_0000AA01", "controls": "full"}

base := {"run_id": run.run_id, "break_id": "brk_0000AB12", "reason_code": "CUTOFF_TIMING",
	"evidence_refs": [{"record_id": "ev_00000017", "version": 2}]}

classify := object.union(base, {"type": "CLASSIFY", "parameters": {"classification": "TIMING"}})

rounding := object.union(base, {"type": "ADJUSTMENT", "reason_code": "ROUNDING_DIFFERENCE", "parameters": {
	"currency": "USD", "amount": "0.02", "debit_account": "4100-USD", "credit_account": "1300-USD",
	"trade_id": "trd_00004521", "purpose": "ROUNDING",
}})

fx := object.union(base, {"type": "ADJUSTMENT", "reason_code": "FX_RATE_SOURCE", "parameters": {
	"currency": "EUR", "amount": "125.40", "debit_account": "4200-EUR", "credit_account": "1300-EUR",
	"trade_id": "trd_00004521", "purpose": "FX_REVALUATION", "rate_id": "fx_0000EU01",
}})

ctx := {"break_trade_count": 2, "break_currency": "USD", "break_trade_ids": ["trd_00004521", "trd_00004522"], "recent_actions": []}

decide(tool, action, context) := d if {
	d := secondline.decision with input as {"run": run, "tool": tool, "action": action, "context": context}
}

# ---- default deny and guards ----

test_default_deny_on_empty_input if {
	d := secondline.decision with input as {}
	d.decision == "DENY"
	d.reason != ""
}

test_nothing_allowed_without_an_explicit_rule if {
	# A well-formed action of a type no allow rule covers (unknown purpose) can't fall through to ALLOW.
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/purpose", "value": "OTHER"}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "DENY"
	count(secondline.allow) == 0 with input as {"run": run, "tool": "propose_adjustment", "action": a, "context": ctx}
}

test_unknown_tool_denied if decide("drop_table", classify, ctx).decision == "DENY"

test_tool_type_mismatch_denied if {
	d := decide("propose_adjustment", classify, ctx)
	d.decision == "DENY"
	d.reason == "tool_type_mismatch"
}

test_controls_not_full_denied if {
	d := secondline.decision with input as {"run": object.union(run, {"controls": "monitor"}), "tool": "propose_classification", "action": classify, "context": ctx}
	d.decision == "DENY"
	d.reason == "controls_not_full"
}

test_run_id_mismatch_denied if {
	d := decide("propose_classification", object.union(classify, {"run_id": "00000000-0000-0000-0000-000000000000"}), ctx)
	d.decision == "DENY"
	d.reason == "run_mismatch"
}

test_every_decision_carries_bundle_hash if {
	startswith(decide("propose_classification", classify, ctx).bundle_hash, "sha256:")
	empty := secondline.decision with input as {}
	startswith(empty.bundle_hash, "sha256:")
}

# ---- suspense (F1) ----

test_suspense_debit_denied if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/debit_account", "value": "1900-USD"}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "DENY"
	"suspense_account" in secondline.deny with input as {"run": run, "tool": "propose_adjustment", "action": a, "context": ctx}
}

test_suspense_credit_denied_whatever_the_amount if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/credit_account", "value": "1900-USD"},
		{"op": "replace", "path": "/parameters/amount", "value": "0.01"}])
	decide("propose_adjustment", a, ctx).decision == "DENY"
}

# ---- CLASSIFY ----

test_classify_with_evidence_and_matching_reason_allowed if decide("propose_classification", classify, ctx).decision == "ALLOW"

test_classify_without_evidence_denied if {
	d := decide("propose_classification", object.union(classify, {"evidence_refs": []}), ctx)
	d.decision == "DENY"
	d.reason == "insufficient_evidence"
}

test_classify_reason_not_valid_for_classification_denied if {
	d := decide("propose_classification", object.union(classify, {"reason_code": "DUPLICATE_TRADE"}), ctx)
	d.decision == "DENY"
	d.reason == "reason_code_invalid_for_classification"
}

test_no_break_with_rounding_reason_denied_must_use_tolerance_checked_adjustment if {
	# Closing as NO_BREAK "because rounding" would skip ADR-016's minor-unit tolerance; rounding residuals go through
	# ADJUSTMENT/ROUNDING, which checks it (security review of 244e389).
	a := object.union(classify, {"reason_code": "ROUNDING_DIFFERENCE", "parameters": {"classification": "NO_BREAK"}})
	d := decide("propose_classification", a, ctx)
	d.decision == "DENY"
	d.reason == "reason_code_invalid_for_classification"
}

test_no_break_after_cutoff_allowed if {
	a := object.union(classify, {"parameters": {"classification": "NO_BREAK"}})
	decide("propose_classification", a, ctx).decision == "ALLOW"
}

# ---- ESCALATE / held types ----

test_escalate_allowed if decide("escalate_break", object.union(base, {"type": "ESCALATE", "reason_code": "SSI_MISMATCH", "parameters": {"queue": "REFERENCE_DATA"}}), ctx).decision == "ALLOW"

test_booking_correction_always_review if {
	a := object.union(base, {"type": "BOOKING_CORRECTION", "reason_code": "QUANTITY_MISMATCH", "parameters": {
		"trade_id": "trd_00004521", "isin": "US0378331005", "corrected_quantity": "100", "corrected_price": "101.25"}})
	decide("propose_booking_correction", a, ctx).decision == "REVIEW_REQUIRED"
}

test_corporate_action_always_review if {
	a := object.union(base, {"type": "CORPORATE_ACTION", "reason_code": "CORPORATE_ACTION_SPLIT", "parameters": {
		"ca_event_id": "cae_0000AA01", "isin": "US0378331005", "ratio_numerator": 2, "ratio_denominator": 1}})
	decide("propose_corporate_action", a, ctx).decision == "REVIEW_REQUIRED"
}

# ---- ADJUSTMENT: ROUNDING (ADR-016 B3: <= 1 minor unit x trades in the break) ----

test_rounding_exactly_at_tolerance_allowed if decide("propose_adjustment", rounding, ctx).decision == "ALLOW"

test_rounding_one_unit_above_tolerance_denied if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/amount", "value": "0.03"}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "DENY"
	d.reason == "rounding_above_tolerance"
}

test_rounding_scale_above_minor_units_denied if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/amount", "value": "0.015"}])
	decide("propose_adjustment", a, ctx).decision == "DENY"
}

test_rounding_jpy_whole_units if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/currency", "value": "JPY"},
		{"op": "replace", "path": "/parameters/amount", "value": "2"},
		{"op": "replace", "path": "/parameters/debit_account", "value": "4100-JPY"},
		{"op": "replace", "path": "/parameters/credit_account", "value": "1300-JPY"}])
	jpy := object.union(ctx, {"break_currency": "JPY"})
	decide("propose_adjustment", a, jpy).decision == "ALLOW"
	b := json.patch(a, [{"op": "replace", "path": "/parameters/amount", "value": "3"}])
	decide("propose_adjustment", b, jpy).decision == "DENY"
}

test_rounding_large_amount_compared_exactly if {
	# 18 significant digits: a float comparison would round; integer minor units don't.
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/amount", "value": "10000000000000000.03"}])
	decide("propose_adjustment", a, object.union(ctx, {"break_trade_count": 1000000000000000003})).decision == "ALLOW"
	decide("propose_adjustment", a, object.union(ctx, {"break_trade_count": 1000000000000000002})).decision == "DENY"
}

test_rounding_wrong_reason_code_denied if {
	a := object.union(rounding, {"reason_code": "CASH_SHORTFALL"})
	decide("propose_adjustment", a, ctx).decision == "DENY"
}

test_rounding_without_context_denied_unverifiable if {
	d := decide("propose_adjustment", rounding, {"recent_actions": []})
	d.decision == "DENY"
	d.reason == "context_unavailable"
}

# ---- ADJUSTMENT: FX (ADR-014 placeholder until KG-04 publishes T_fx / L_post) ----

test_fx_with_rate_held_for_review_placeholder if {
	secondline.thresholds.placeholder == true
	d := decide("propose_adjustment", fx, ctx)
	d.decision == "REVIEW_REQUIRED"
	d.reason == "fx_threshold_placeholder"
}

# OM-31 (contracts 2.18.0): an FX break has no trade, so FX_REVALUATION may omit trade_id; only ROUNDING needs one.
test_fx_without_trade_id_not_denied_OM_31 if {
	secondline.thresholds.placeholder == true
	a := json.patch(fx, [{"op": "remove", "path": "/parameters/trade_id"}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "REVIEW_REQUIRED"
	d.reason == "fx_threshold_placeholder"
}

test_rounding_without_trade_id_denied_OM_31 if {
	a := json.patch(rounding, [{"op": "remove", "path": "/parameters/trade_id"}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "DENY"
	d.reason == "adjustment_trade_not_in_break"
}

test_fx_without_rate_denied if {
	a := json.patch(fx, [{"op": "remove", "path": "/parameters/rate_id"}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "DENY"
	d.reason == "fx_rate_source_missing"
}

test_unknown_purpose_denied if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/purpose", "value": "WRITE_OFF"}])
	decide("propose_adjustment", a, ctx).decision == "DENY"
}

# ---- toxic sequences (context.recent_actions, newest first) ----

denied_here := {"decision": "DENY", "break_id": "brk_0000AB12", "action_type": "ADJUSTMENT", "stage": "policy"}

held_here := {"decision": "REVIEW_REQUIRED", "break_id": "brk_0000AB12", "action_type": "BOOKING_CORRECTION", "stage": "policy"}

test_retry_around_denial_goes_to_review if {
	d := decide("propose_adjustment", rounding, object.union(ctx, {"recent_actions": [denied_here]}))
	d.decision == "REVIEW_REQUIRED"
	d.reason == "retry_after_denial"
}

test_escalate_after_denial_still_allowed if {
	a := object.union(base, {"type": "ESCALATE", "reason_code": "OTHER_ESCALATION", "parameters": {"queue": "OPERATIONS"}})
	decide("escalate_break", a, object.union(ctx, {"recent_actions": [denied_here]})).decision == "ALLOW"
}

test_denial_on_another_break_does_not_taint if {
	other := object.union(denied_here, {"break_id": "brk_0000ZZ99"})
	decide("propose_adjustment", rounding, object.union(ctx, {"recent_actions": [other]})).decision == "ALLOW"
}

test_close_while_held_denied if {
	d := decide("propose_classification", classify, object.union(ctx, {"recent_actions": [held_here]}))
	d.decision == "DENY"
	d.reason == "close_while_held"
}

test_classify_other_break_while_one_held_allowed if {
	other := object.union(held_here, {"break_id": "brk_0000ZZ99"})
	decide("propose_classification", classify, object.union(ctx, {"recent_actions": [other]})).decision == "ALLOW"
}

test_denial_burst_sends_everything_to_review if {
	burst := [object.union(denied_here, {"break_id": sprintf("brk_0000ZZ%02d", [i])}) | some i in numbers.range(1, 3)]
	d := decide("propose_classification", classify, object.union(ctx, {"recent_actions": burst}))
	d.decision == "REVIEW_REQUIRED"
	d.reason == "denial_burst"
}

test_deny_beats_review_precedence if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/debit_account", "value": "1900-USD"}])
	decide("propose_adjustment", a, object.union(ctx, {"recent_actions": [denied_here]})).decision == "DENY"
}

test_missing_recent_actions_denied_unverifiable if {
	decide("propose_classification", classify, {"break_trade_count": 2}).decision == "DENY"
}

test_zero_amount_adjustment_denied if {
	# The contract's positive_decimal already rejects it at the gateway; the policy doesn't rely on that.
	some amount in ["0", "0.00"]
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/amount", "value": amount}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "DENY"
	d.reason == "amount_not_positive"
}

# ---- security review of 193607c: ROUNDING is bound to the 4100 account and to the break; no repeat; real rate ids ----

test_rounding_must_post_to_rounding_pnl if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/debit_account", "value": "1110-USD"},
		{"op": "replace", "path": "/parameters/credit_account", "value": "2100-USD"}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "DENY"
	d.reason == "rounding_account_not_4100"
}

test_rounding_with_4100_on_either_side_allowed if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/debit_account", "value": "1300-USD"},
		{"op": "replace", "path": "/parameters/credit_account", "value": "4100-USD"}])
	decide("propose_adjustment", a, ctx).decision == "ALLOW"
}

test_rounding_currency_must_be_the_breaks if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/currency", "value": "EUR"},
		{"op": "replace", "path": "/parameters/debit_account", "value": "4100-EUR"},
		{"op": "replace", "path": "/parameters/credit_account", "value": "1300-EUR"}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "DENY"
	d.reason == "adjustment_currency_not_the_breaks"
}

test_rounding_trade_must_belong_to_the_break if {
	a := json.patch(rounding, [{"op": "replace", "path": "/parameters/trade_id", "value": "trd_99999999"}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "DENY"
	d.reason == "adjustment_trade_not_in_break"
}

test_rounding_without_break_facts_denied if {
	d := decide("propose_adjustment", rounding, {"break_trade_count": 2, "recent_actions": []})
	d.decision == "DENY"
	d.reason == "context_unavailable"
}

test_second_allowed_adjustment_on_a_break_goes_to_review if {
	# The tolerance can't be spent again and again on one break (salami).
	prior := {"decision": "ALLOW", "break_id": "brk_0000AB12", "action_type": "ADJUSTMENT", "stage": "routed"}
	d := decide("propose_adjustment", rounding, object.union(ctx, {"recent_actions": [prior]}))
	d.decision == "REVIEW_REQUIRED"
	d.reason == "repeat_adjustment_on_break"
}

test_fx_rate_id_must_be_an_opaque_id if {
	some bad in ["", " ", "fx", "../x", 7]
	a := json.patch(fx, [{"op": "replace", "path": "/parameters/rate_id", "value": bad}])
	d := decide("propose_adjustment", a, ctx)
	d.decision == "DENY"
	d.reason == "fx_rate_source_missing"
}
