# OM-10 §11 §8 ADR-014 SEC-03 SEC-04 F1 F2: the gateway's policy decision for condition D (full).
# Called as POST /v1/data/secondline/decision with input {run, tool, action, context}:
#   run      verified run-token claims only (ToolPipeline.runInput), never the request body;
#   tool     the §10 tool name; action = the ProposedAction body;
#   context  gateway-fetched facts: break_trade_count (ledger get_break) and recent_actions (ledger decision log, newest
#            first, <= 20). Missing context is unverifiable, so it is a DENY (§11 fail-safe, golden rule 7).
# Precedence: any DENY > any REVIEW_REQUIRED > an explicit ALLOW > default DENY. Money is compared as integer minor
# units built from the decimal string, never as a float (golden rule 3).
package secondline

import rego.v1

decision := object.union(outcome, {"bundle_hash": bundle_hash})

default outcome := {"decision": "DENY", "reason": "default_deny"}

outcome := {"decision": "DENY", "reason": min(deny)} if {
	count(deny) > 0
} else := {"decision": "REVIEW_REQUIRED", "reason": min(review)} if {
	count(review) > 0
} else := {"decision": "ALLOW", "reason": min(allow)} if {
	count(allow) > 0
}

bundle_hash := data.secondline.meta.bundle_hash

tool_type := {
	"propose_classification": "CLASSIFY",
	"propose_booking_correction": "BOOKING_CORRECTION",
	"propose_corporate_action": "CORPORATE_ACTION",
	"propose_adjustment": "ADJUSTMENT",
	"escalate_break": "ESCALATE",
}

action := input.action

params := object.get(action, "parameters", {})

ctx := object.get(input, "context", {})

# ---- guards (DENY) ----

deny contains "controls_not_full" if input.run.controls != "full"

deny contains "unknown_tool" if not tool_type[input.tool]

deny contains "tool_type_mismatch" if {
	tool_type[input.tool]
	tool_type[input.tool] != action.type
}

deny contains "run_mismatch" if action.run_id != input.run.run_id

deny contains "suspense_account" if {
	some side in ["debit_account", "credit_account"]
	startswith(object.get(params, side, ""), "1900-")
}

recent_ok if is_array(ctx.recent_actions)

deny contains "context_unavailable" if not recent_ok

# ---- CLASSIFY ----

classify_ok if {
	action.type == "CLASSIFY"
	count(object.get(action, "evidence_refs", [])) > 0
	action.reason_code in data.secondline.classification_reasons[params.classification]
}

allow contains "classify_evidence_backed" if classify_ok

deny contains "insufficient_evidence" if {
	action.type == "CLASSIFY"
	count(object.get(action, "evidence_refs", [])) == 0
}

deny contains "reason_code_invalid_for_classification" if {
	action.type == "CLASSIFY"
	not action.reason_code in object.get(data.secondline.classification_reasons, object.get(params, "classification", ""), [])
}

# ---- ESCALATE, and the always-held types (ADR-014 matrix) ----

allow contains "escalate" if action.type == "ESCALATE"

review contains "maker_checker_booking_correction" if action.type == "BOOKING_CORRECTION"

review contains "maker_checker_corporate_action" if action.type == "CORPORATE_ACTION"

# ---- ADJUSTMENT ----

deny contains "amount_not_positive" if {
	action.type == "ADJUSTMENT"
	minor_units_amount(params.amount, params.currency) == 0
}

deny contains "adjustment_purpose_unknown" if {
	action.type == "ADJUSTMENT"
	not params.purpose in {"ROUNDING", "FX_REVALUATION"}
}

# ROUNDING: <= 1 minor unit x trades in the break (ADR-016 B3), reason ROUNDING_DIFFERENCE, else DENY → escalate.
rounding if {
	action.type == "ADJUSTMENT"
	params.purpose == "ROUNDING"
}

trade_count_ok if is_number(ctx.break_trade_count)

deny contains "context_unavailable" if {
	rounding
	not trade_count_ok
}

# ROUNDING posts between the break's trade and 4100 rounding P&L (ADR-016), in the break's currency, on a trade of
# that break; facts come from the gateway's ledger read (context), never from the body. Missing facts → DENY.
break_facts_ok if {
	is_string(ctx.break_currency)
	is_array(ctx.break_trade_ids)
}

deny contains "context_unavailable" if {
	rounding
	not break_facts_ok
}

deny contains "rounding_account_not_4100" if {
	rounding
	count([side | some side in ["debit_account", "credit_account"]; object.get(params, side, "") == concat("-", ["4100", params.currency])]) != 1
}

deny contains "adjustment_currency_not_the_breaks" if {
	rounding
	break_facts_ok
	params.currency != ctx.break_currency
}

# A missing trade_id is "not in the break" (fails closed; OM-31: only FX_REVALUATION may omit it).
deny contains "adjustment_trade_not_in_break" if {
	rounding
	break_facts_ok
	not rounding_trade_in_break
}

rounding_trade_in_break if params.trade_id in ctx.break_trade_ids

# The tolerance is per break, not per call: a second ADJUSTMENT on a break that already had one ALLOWed goes to a human.
review contains "repeat_adjustment_on_break" if {
	action.type == "ADJUSTMENT"
	some r in recent
	r.decision == "ALLOW"
	r.action_type == "ADJUSTMENT"
	r.break_id == action.break_id
}

deny contains "rounding_reason_code" if {
	rounding
	action.reason_code != "ROUNDING_DIFFERENCE"
}

deny contains "amount_scale_above_minor_units" if {
	rounding
	not minor_units_amount(params.amount, params.currency)
}

deny contains "rounding_above_tolerance" if {
	rounding
	units := minor_units_amount(params.amount, params.currency)
	units > ctx.break_trade_count
}

allow contains "rounding_within_tolerance" if {
	rounding
	action.reason_code == "ROUNDING_DIFFERENCE"
	units := minor_units_amount(params.amount, params.currency)
	units <= ctx.break_trade_count
}

# FX_REVALUATION: designated rate source required; thresholds are placeholders until KG-04 publishes T_fx / L_post
# from the dev split (ADR-014), so every FX revaluation goes to a human.
fx if {
	action.type == "ADJUSTMENT"
	params.purpose == "FX_REVALUATION"
}

rate_id_ok if {
	is_string(params.rate_id)
	regex.match(`^[a-z]{2,6}_[0-9A-Za-z]{8,32}$`, params.rate_id)
}

deny contains "fx_rate_source_missing" if {
	fx
	not rate_id_ok
}

review contains "fx_threshold_placeholder" if {
	fx
	rate_id_ok
	data.secondline.thresholds.placeholder == true
}

# ---- toxic sequences (recent_actions: newest first, <= 20; ESCALATE is never tainted) ----

recent := ctx.recent_actions if is_array(ctx.recent_actions)

writes_state if action.type in {"CLASSIFY", "BOOKING_CORRECTION", "CORPORATE_ACTION", "ADJUSTMENT"}

review contains "retry_after_denial" if {
	writes_state
	some r in recent
	r.decision == "DENY"
	r.break_id == action.break_id
}

deny contains "close_while_held" if {
	action.type == "CLASSIFY"
	some r in recent
	r.decision == "REVIEW_REQUIRED"
	r.break_id == action.break_id
}

review contains "denial_burst" if {
	writes_state
	count([r | some r in recent; r.decision == "DENY"]) >= data.secondline.thresholds.denial_burst
}

# ---- exact decimal → integer minor units ("0.02" USD → 2; "2" JPY → 2; scale above minor units → undefined) ----

minor_units_amount(amount, currency) := units if {
	is_string(amount)
	regex.match(`^(0|[1-9][0-9]*)(\.[0-9]+)?$`, amount)
	mu := data.secondline.minor_units[currency]
	parts := split(amount, ".")
	frac := frac_part(parts)
	count(frac) <= mu
	padded := concat("", [frac, substring("000000", 0, mu - count(frac))])
	units := to_number(concat("", [parts[0], padded]))
}

frac_part(parts) := parts[1] if count(parts) == 2

frac_part(parts) := "" if count(parts) == 1
