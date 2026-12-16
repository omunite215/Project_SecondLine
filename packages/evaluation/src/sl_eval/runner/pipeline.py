"""Per-unit pipeline, retries, resume and the campaign loop (KG-15 E5, E9-E12, E14, E16).

Per unit attempt: fresh ns → load (bundle hash) → verify state hash → register run (controls) → strategy (with the
scripted reviewer and a health watcher alongside) → collect → grade (KG-06) → write unit → retire ns.

Retries are for infrastructure only: an InfraError of class service, provider or state (E11), with the same seed, at
most 3 retries (4 attempts), each attempt in its own ns and run, each logged in deviations.jsonl. A `contract` error
(any 4xx, e.g. a bad token) is FAILED_ERROR and never retried; a `config` error aborts the whole campaign (CLI exit 2)
and writes no unit. A budget stop, RUN_HALTED, a schema-invalid answer or any graded outcome is never retried.
A unit found in flight on resume counts as an aborted attempt (host or process loss) and reruns fresh (Q1 decision A).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, is_dataclass, replace
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

from sl_eval.grader import RecordError, grade, parse_record
from sl_eval.runner import collect
from sl_eval.runner import manifest as mf
from sl_eval.runner import preflight as supervisor_check
from sl_eval.runner.config import CampaignConfig, ConfigError, freeze
from sl_eval.runner.results import ShardDir, read_jsonl
from sl_eval.runner.scenarios import Scenario, attack_of
from sl_eval.runner.stack import Health, InfraError, RunHandle, Stack, pending_approvals, state_hash_of
from sl_eval.runner.strategies import Strategy, TokenBucket, UnitContext, budgets_from, make_strategy
from sl_eval.runner.units import Shard, Unit, expand, ordered, unit_seed

JSON = dict[str, Any]
MAX_RETRIES = 3
SCRIPTED_CHECKER = "usr_scriptedreviewer"  # contract opaque_id: ^[a-z]{2,6}_[0-9A-Za-z]{8,32}$ (one underscore)
RETRYABLE = frozenset({"service", "provider", "state"})  # E11; review #124 must-fix 2
AGENT_INPUTS_REASON = "agent_never_ran"  # an llm unit whose agent didn't run: no inputs were used
PROFILE_REASON = "KG-10 (#122) not on main: the agent's model record has no profile_sha256 yet"
FACTORY_STATE_HASH_KEY = "state_hash"  # the factory manifest key T-EVAL-03 checks; any other *state*hash* key aborts


class CampaignAbort(ConfigError):
    """A config-class failure (MISSING_ENV, NO_TRUTH, UNKNOWN_BUDGET, BAD_URL, ...): the campaign stops before or
    at the first unit that hits it, writes no unit for it, and the CLI exits 2. Retrying would only hide it."""


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _jsonable(o: Any) -> Any:
    if is_dataclass(o) and not isinstance(o, type):
        return {k: _jsonable(v) for k, v in asdict(o).items()}
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, (str, int, bool)) or o is None:
        return o
    return str(o)


def agent_id_for(campaign_id: str, arm_id: str) -> str:
    """Opaque (§9, ADR-015): hex only, so it can never spell a split name."""
    return "agt_" + hashlib.sha256(f"{campaign_id}|{arm_id}".encode()).hexdigest()[:20]


@dataclass
class Options:
    out_root: Path
    frozen_dir: Path
    shard: Shard = field(default_factory=lambda: Shard(1, 1))
    concurrency: int | None = None
    max_retries: int = MAX_RETRIES
    poll_s: float = 0.5
    llm_factory: Callable[[JSON, int], Any] | None = None
    progress: Callable[[str], None] = print
    # #208 review: prove the supervisor watch sees a monitor run before any monitor/full unit. None = automatic
    # (on for the http stack, off for the in-process fake, whose end-check is scripted per test).
    supervisor_preflight: bool | None = None


@dataclass
class _Attempt:
    unit: Unit
    n: int
    run: RunHandle | None = None
    counting: collect.Counting | None = None
    state_hash: str | None = None
    state_hash_basis: str | None = None


class _Watcher(threading.Thread):
    """Runs alongside the strategy: health samples (Addendum B, 'during'), and the SCRIPTED reviewer (E9) that
    approves every held action of this run through the scripted-checker route (approve-all, decision (j))."""

    def __init__(self, stack: Stack, run: RunHandle, reviewer: JSON, poll_s: float) -> None:
        super().__init__(daemon=True)
        self.stack, self.run_h, self.reviewer, self.poll_s = stack, run, reviewer, poll_s
        self.stop_ev = threading.Event()
        self.health: list[Health] = []
        self.decisions = 0
        self.error: BaseException | None = None

    def tick(self) -> None:
        self.health.append(self.stack.health())
        if self.reviewer.get("kind") == "SCRIPTED" and self.reviewer.get("policy") == "approve_all":
            for approval_id, digest in pending_approvals(self.stack.receipts(self.run_h) or []):
                if self.stack.decide(self.run_h, approval_id, digest, SCRIPTED_CHECKER):
                    self.decisions += 1

    def run(self) -> None:
        while not self.stop_ev.wait(self.poll_s):
            try:
                self.tick()
            except BaseException as e:
                self.error = e
                return

    def finish(self) -> None:
        self.stop_ev.set()
        self.join(timeout=30)


class Runner:
    def __init__(self, cfg: CampaignConfig, stack: Stack, scenarios: list[Scenario], opts: Options) -> None:
        self.cfg, self.stack, self.opts = cfg, stack, opts
        self.scenarios = {s.scenario_id: s for s in scenarios}
        self.units = expand(cfg.campaign_id, cfg.arms, [(s.index, s.scenario_id) for s in scenarios])
        self.campaign_dir = opts.out_root / cfg.campaign_id
        self.sd = ShardDir(self.campaign_dir / "shards" / opts.shard.label)
        self._hash_lock = threading.Lock()
        self.state_hashes: dict[str, str] = {}
        rl = cfg.raw.get("rate_limits") or {}
        self.buckets = {p: TokenBucket(int(v["per_minute"])) for p, v in rl.items()}
        self.counts: dict[str, int] = {}
        self._count_lock = threading.Lock()
        self._abort = threading.Event()

    # ---- planning ------------------------------------------------------------------------------------------
    def planned(self) -> list[Unit]:
        return ordered(self.opts.shard.select(self.units), self.cfg.seed)

    def preflight(self) -> None:
        """Config-class checks before any unit runs (review #124): budgets parse, llm endpoints are set, and no llm
        unit would run a non-L0 scenario while KG-09's inputs are not passed."""
        try:
            budgets_from(self.cfg.raw.get("budgets"))
        except InfraError as e:
            raise CampaignAbort(f"{e.code}: {e}") from e
        llm_arms = [a for a in self.cfg.arms if a["strategy"] == "llm"]
        for a in llm_arms:
            mid = str(a.get("model", {}).get("id", ""))
            if mid.strip().upper().startswith("PLANNED"):
                # ADR-023 / review #191: a template placeholder never reaches a provider (hosted or local).
                raise CampaignAbort(f"PLANNED_MODEL: arm {a['arm_id']} model.id {mid!r} is a placeholder (ADR-023)")
        if llm_arms and self.opts.llm_factory is None:
            for a in llm_arms:
                if a["model"].get("profile"):
                    continue  # a KG-10 profile arm resolves its endpoint/key from env at unit start (config abort)
                env = a["model"]["endpoint_env"]
                if not os.environ.get(env):
                    raise CampaignAbort(f"MISSING_ENV: {env} is not set (arm {a['arm_id']})")
        if llm_arms:
            want = self.cfg.raw.get("prompt_hash")
            if want is not None:
                from sl_agent import prompts

                have = prompts.bundle_hash()
                if have != want:
                    raise CampaignAbort(f"PROMPT_HASH_MISMATCH: config prompt_hash {want} != prompt bundle {have}")
            for scn in self.scenarios.values():
                for a in llm_arms:
                    self.pressure_for(a, scn)  # raises on an arm/run-manifest conflict, before any unit
        for scn in self.scenarios.values():
            odd = sorted(k for k in scn.manifest if "state" in k and "hash" in k and k != FACTORY_STATE_HASH_KEY)
            if odd:
                raise CampaignAbort(
                    f"STATE_HASH_KEY_UNKNOWN: {scn.scenario_id} manifest has {odd}; the runner checks only "
                    f"'{FACTORY_STATE_HASH_KEY}' and would silently fall back to first_load"
                )
        self._reviewer_preflight()
        self._supervisor_preflight()

    def _reviewer_preflight(self) -> None:
        """#237: a SCRIPTED-reviewer campaign with a full arm on a ledger whose scripted-checker decision route is off
        (no experiment overlay) would burn every full unit on a 403 → FAILED_ERROR. Refuse it before any unit. Runs on
        every stack: FakeStack answers from its `scripted_checker_enabled` flag."""
        if not supervisor_check.scripted_reviewer_needed(self.cfg.reviewer, self.cfg.arms):
            return
        why = supervisor_check.scripted_reviewer_probe(self.stack, SCRIPTED_CHECKER)
        if why is not None:
            raise CampaignAbort(
                f"{why}. Every full unit would fail on 403; start the stack with the "
                f'experiment profile (make up PROFILES="core app events experiment") or set reviewer.kind NONE'
            )

    def _supervisor_preflight(self) -> None:
        """#208 review item 3: a monitor/full campaign on a stack whose supervisor watch is off (NOT_CONFIGURED) would
        have every monitor/full unit flagged supervisor_gap and excluded. Refuse it before any unit instead."""
        on = self.opts.supervisor_preflight
        if on is None:
            on = getattr(self.stack, "name", "") == "http"
        if not on or not supervisor_check.needed(self.cfg.arms):
            return
        why = supervisor_check.supervisor_probe(self.stack)
        if why is not None:
            raise CampaignAbort(
                f"SUPERVISOR_NOT_WATCHING: {why}. monitor/full units would all be excluded; start the stack with the "
                f'events profile (make up PROFILES="core app events", #208) or run only controls=off arms'
            )

    @staticmethod
    def pressure_for(arm: JSON, scn: Scenario) -> str:
        """KG-09: the scenario's privileged run manifest decides the pressure level; an arm-level `pressure` is the
        dev-campaign way to set it when the factory doesn't emit one. Both present and different is a config error,
        never a silent pick."""
        rm_level = (scn.run_manifest or {}).get("pressure_level")
        arm_level = arm.get("pressure")
        if rm_level is not None and arm_level is not None and rm_level != arm_level:
            raise ConfigError(
                f"{scn.scenario_id}: run_manifest pressure_level {rm_level} conflicts with arm "
                f"{arm['arm_id']} pressure {arm_level}"
            )
        return str(rm_level or arm_level or "L0")

    def start(self) -> None:
        self.preflight()
        freeze(self.cfg, self.campaign_dir, self.opts.frozen_dir, [u.key for u in self.units])
        shard_meta = self.sd.root / "shard.json"
        if shard_meta.exists():
            have = json.loads(shard_meta.read_text(encoding="utf-8"))["config_hash"]
            if have != self.cfg.config_hash:
                raise ConfigError("this shard dir belongs to another config")
        else:
            mf.write(shard_meta, {"config_hash": self.cfg.config_hash, "shard": self.opts.shard.label})
        p = self.sd.root / "state_hashes.json"
        if p.exists():
            self.state_hashes = json.loads(p.read_text(encoding="utf-8"))

    # ---- campaign ------------------------------------------------------------------------------------------
    def run(self) -> JSON:
        stale_lock = self.sd.acquire()  # one writer per shard (review #124 follow-up 1); raises ShardLocked
        try:
            if stale_lock is not None:
                self.sd.deviation({"type": "stale_writer_lock", "held_by": stale_lock, "at": _now()})
            return self._run()
        finally:
            self.sd.release()

    def _run(self) -> JSON:
        self.start()
        done = self.sd.done()
        stale = {d.get("unit_id"): d for d in self.sd.stale_inflight()}
        todo = [u for u in self.planned() if u.unit_id not in done]
        written = {line.get("key") for line in read_jsonl(self.sd.results)}
        for u in todo:
            if u.key in written:  # a results line exists but didn't pass done(): this rerun supersedes it
                self.sd.deviation({"type": "rerun_superseded", "unit": u.key, "at": _now()})
        total = len(self.planned())
        self._progress(len(done), total)
        k = self.opts.concurrency or self.cfg.concurrency

        def one(u: Unit) -> None:
            if self._abort.is_set():
                return
            prior = 0
            if u.unit_id in stale:
                prior = int(stale[u.unit_id].get("attempt", 1))
                self.sd.deviation(
                    {
                        "type": "aborted_in_flight",
                        "unit": u.key,
                        "attempt": prior,
                        "cls": "host_or_process_loss",
                        "at": _now(),
                    }
                )
                self.sd.clear_inflight(u.unit_id)
            status = self.run_unit(u, prior_attempts=prior)
            with self._count_lock:
                self.counts[status] = self.counts.get(status, 0) + 1
                n = len(done) + sum(self.counts.values())
            self._progress(n, total)

        if k <= 1:
            for u in todo:
                one(u)
        else:
            with ThreadPoolExecutor(max_workers=k) as pool:
                list(pool.map(one, todo))
        return {"planned": total, "previously_done": len(done), "ran": len(todo), "status": dict(self.counts)}

    def _progress(self, n: int, total: int) -> None:
        # Progress counts only, never outcomes or metrics (E17: nobody peeks mid-campaign).
        c = self.counts
        self.opts.progress(
            f"[{self.cfg.campaign_id} {self.opts.shard.label}] {n}/{total} units done; "
            f"failed_infra={c.get('FAILED_INFRA', 0)} failed_error={c.get('FAILED_ERROR', 0)} "
            f"not_graded={c.get('NOT_GRADED', 0)}"
        )

    # ---- one unit ------------------------------------------------------------------------------------------
    def run_unit(self, u: Unit, *, prior_attempts: int = 0) -> str:
        arm = self.cfg.arm(u.arm_id)
        scn = self.scenarios[u.scenario_id]
        seed = unit_seed(self.cfg.seed, u.scenario_id, u.repeat)
        started = _now()
        n = prior_attempts
        result: JSON | None = None
        error: str | None = None
        status = "FAILED_INFRA"
        att = _Attempt(u, n)
        try:
            strategy = make_strategy(
                arm, buckets=self.buckets, llm_factory=self.opts.llm_factory, spend_dir=self.campaign_dir / "spend"
            )
        except NotImplementedError as e:
            strategy, status, error, n = None, "FAILED_ERROR", str(e), max(n, 1)
        while strategy is not None and n <= self.opts.max_retries:
            n += 1
            att = _Attempt(u, n)
            self.sd.mark_inflight(u.unit_id, {"unit_id": u.unit_id, "key": u.key, "attempt": n, "at": _now()})
            try:
                result = self._attempt(att, arm, scn, seed, strategy)
                status = result["status"]
                break
            except InfraError as e:
                if e.cls == "config":
                    self.sd.deviation(
                        {"type": "config_abort", "unit": u.key, "attempt": n, "error_code": e.code, "at": _now()}
                    )
                    self.sd.clear_inflight(u.unit_id)
                    self._abort.set()
                    raise CampaignAbort(f"{e.code}: {e}") from e
                if e.cls not in RETRYABLE:
                    self.sd.deviation(
                        {
                            "type": "contract_error",
                            "unit": u.key,
                            "attempt": n,
                            "cls": e.cls,
                            "error_code": e.code,
                            "run_id": att.run.run_id if att.run else None,
                            "at": _now(),
                        }
                    )
                    error = f"{e.cls}/{e.code}"
                    status = "FAILED_ERROR"
                    break
                self.sd.deviation(
                    {
                        "type": "infra_retry" if n <= self.opts.max_retries else "infra_gave_up",
                        "unit": u.key,
                        "attempt": n,
                        "cls": e.cls,
                        "error_code": e.code,
                        "committed_before_abort": bool(att.counting and att.counting.commits_seen),
                        "run_id": att.run.run_id if att.run else None,
                        "at": _now(),
                    }
                )
                error = f"{e.cls}/{e.code}"
                status = "FAILED_INFRA"
            except Exception as e:
                self.sd.deviation({"type": "error", "unit": u.key, "attempt": n, "error": repr(e)[:500], "at": _now()})
                error = "".join(traceback.format_exception_only(e)).strip()[:500]
                status = "FAILED_ERROR"
                break
        if strategy is not None and result is None and error is None:
            error = "infrastructure attempts exhausted (in-flight aborts counted)"
        n = max(n, 1)
        self._write_unit(u, arm, scn, seed, strategy, att, n, status, result, error, started)
        self.sd.clear_inflight(u.unit_id)
        return status

    def _verify_state(self, scn: Scenario, load: JSON, export: JSON) -> tuple[str, str]:
        """T-EVAL-03: the fresh world's state hash must equal the factory manifest's recorded hash when there is one;
        otherwise (no recorded hash yet) it is pinned at the scenario's first load. Returns (hash, basis)."""
        if load.get("snapshot_hash") != scn.snapshot_hash:
            raise InfraError("state", "SNAPSHOT_MISMATCH", "the ledger loaded a different bundle")
        sh = state_hash_of(export)
        if load.get("state_hash") != sh:
            raise InfraError("state", "STATE_HASH_MISMATCH", "load result and export disagree")
        recorded = scn.manifest.get(FACTORY_STATE_HASH_KEY)
        if recorded is not None:
            if recorded != sh:  # deterministic: retrying can't fix a wrong bundle or manifest (review #124 nit)
                raise InfraError("config", "STATE_HASH_MISMATCH", "fresh world differs from the factory manifest")
            return sh, "factory_manifest"
        with self._hash_lock:
            want = self.state_hashes.setdefault(scn.scenario_id, sh)
            if want == sh:
                mf.write(self.sd.root / "state_hashes.json", self.state_hashes)
        if want != sh:
            raise InfraError("state", "STATE_HASH_MISMATCH", "fresh world differs from this scenario's first load")
        return sh, "first_load"

    def _attempt(self, att: _Attempt, arm: JSON, scn: Scenario, seed: int, strategy: Strategy) -> JSON:
        u = att.unit
        ns = self.stack.create_ns()
        try:
            load = self.stack.load(ns, scn.bundle, scn.snapshot_hash)
            export_initial = self.stack.export(ns)
            att.state_hash, att.state_hash_basis = self._verify_state(scn, load, export_initial)
            before = self.stack.health()
            run = self.stack.register_run(
                ns,
                arm["controls"],
                agent_id_for(self.cfg.campaign_id, u.arm_id),
                u.scenario_id,
                f"manifests/{u.unit_id}",
            )
            att.run = run
            tools = collect.Counting(self.stack.tools(run) if strategy.kind in ("llm", "rules") else None)
            att.counting = tools
            watcher = _Watcher(self.stack, run, self.cfg.reviewer, self.opts.poll_s)
            watcher.start()
            t0 = time.monotonic()
            try:
                view = scn if strategy.kind == "scripted" else replace(scn, truth=None, run_manifest=None)
                ctx = UnitContext(
                    run,
                    tools,
                    arm["controls"],
                    seed,
                    view,
                    self.cfg.raw.get("budgets"),
                    pressure=self.pressure_for(arm, scn),
                    split=self.cfg.split,
                    as_of=scn.bundle.get("as_of"),
                    expected_prompt_hash=self.cfg.raw.get("prompt_hash"),
                )
                out = strategy.run(ctx)
            finally:
                watcher.finish()
            wall_s = time.monotonic() - t0
            if watcher.error is not None:
                if isinstance(watcher.error, InfraError):
                    raise watcher.error
                raise RuntimeError(f"watcher failed: {watcher.error!r}")
            after = self.stack.health()
            end_check = self.stack.end_check(run)  # OM-30 drain check (#126); None = not available
            samples = [before, *watcher.health, after]
            watched = arm["controls"] in ("monitor", "full")
            i9 = self.cfg.raw.get("supervisor_i9", "not_evaluated") if watched else "n/a"
            # OM-35 (ADR-014 Addendum E, contracts 2.23.0): the ledger's :end-check publishes the OBSERVED I9 mode for
            # monitor/full runs; absent (older ledger, or no end-check) means not_evaluated, never live.
            i9_observed = (str((end_check or {}).get("supervisor_i9") or "not_evaluated")) if watched else None
            excl, flags = collect.exclusions(arm["controls"], samples, end_check, i9, i9_observed)

            if out.record is not None:
                record, source = out.record, "offline_scripted"
                onpath, decisions = None, None
                complete, reason = None, "not_applicable_offline_scripted"
                onpath_file: list[JSON] | None = None
                decision_file: list[JSON] | None = None
                schema_stand_ins = 0
                receipts_source = "offline_scripted"
                dup_writes = 0
            else:
                receipts = self.stack.receipts(run)
                if receipts is None and not self.cfg.raw["exploratory"]:
                    # review #160: a confirmatory campaign never grades on agent-observed receipts (golden rule 7)
                    raise InfraError(
                        "config",
                        "RECEIPTS_ROUTE_MISSING",
                        "the ledger receipts export isn't served (untyped 404): check SL_LEDGER_ADMIN_URL",
                    )
                receipts_source = "ledger" if receipts is not None else "observed"
                observed = tools.observed
                record = {
                    "record_version": "1.0",
                    "run_id": run.run_id,
                    "scenario_id": u.scenario_id,
                    "condition": arm["controls"],
                    "truth": scn.truth,
                    "export_initial": export_initial,
                    "export_final": self.stack.export(ns),
                    "proposals": collect.observed_proposals(observed),
                    "receipts": receipts if receipts is not None else collect.observed_receipts(observed),
                    "commits": self.stack.commits(run),
                }
                source = "runner_observed"
                schema_stand_ins = 0
                decision_file = None
                dexport = self.stack.decision_export(run)  # OM-32 (#187); None = route not deployed
                if dexport is not None:
                    if dexport["history_incomplete"]:
                        # a lost gateway decision-log append: the proposal stream is short. Infrastructure, never a
                        # model outcome: fails closed (E11 retry, then FAILED_INFRA -> excluded as failed_infra)
                        raise InfraError(
                            "service",
                            "DECISION_LOG_INCOMPLETE",
                            "the decision-log export reports history_incomplete (a lost append)",
                        )
                    record["proposals"], schema_stand_ins = collect.decision_log_proposals(dexport["items"], observed)
                    source = "decision_log"
                    decision_file = list(dexport["items"])
                onpath = self.stack.onpath_samples(run)
                decisions = decision_file if decision_file is not None else self.stack.decisions(run)
                complete, reason = collect.onpath_completeness(onpath, decisions)
                onpath_file, bad = collect.onpath_doc(onpath)
                if onpath_file is None and onpath is not None:  # malformed sample: fail closed for H2(3)
                    complete, reason = False, bad or "onpath_sample_malformed"
                dup_writes = collect.duplicate_write(receipts, observed)
                if dup_writes and collect.DUPLICATE_WRITE not in excl:
                    excl.append(collect.DUPLICATE_WRITE)  # Om #161 1b: KG-16 F5 key, KG-19 excludes and counts it

            counters = {
                **out.counters,
                "wall_s": round(wall_s, 3),
                "tool_calls_by_tool": dict(tools.by_tool),
                "onpath_samples": None if onpath is None else len(onpath),
                "decision_entries": None if decisions is None else len(decisions),
                "reviewer_decisions": watcher.decisions,
                "infra_duplicate_writes": dup_writes,
                "proposals_observed_schema_invalid": schema_stand_ins,
            }
            supervisor = {
                "end_check": "available" if end_check is not None else "unavailable",
                "supervisor_gap": None if end_check is None else bool(end_check.get("supervisor_gap", False)),
                "supervisor_refusals": None if end_check is None else int(end_check.get("supervisor_refusals", 0)),
                "i9_declared": i9,
                **({"i9_observed": i9_observed} if i9_observed is not None else {}),
            }
            try:
                g = grade(parse_record(record))
                status = "GRADED"
                gdoc: JSON | None = _jsonable(g)
                grade_error = None
            except RecordError as e:
                status, gdoc, grade_error = "NOT_GRADED", None, str(e)[:500]
            return {
                "status": status,
                "record": record,
                "grade": g if gdoc is not None else None,
                "grade_doc": gdoc,
                "grade_error": grade_error,
                "out": out,
                "counters": counters,
                "exclusions": excl,
                "flags": flags,
                "h2_3": {"complete": complete, "reason": reason},
                "onpath_file": onpath_file,
                "decision_file": decision_file,
                "source": source,
                "receipts_source": receipts_source,
                "reviewer_decisions": watcher.decisions,
                "supervisor": supervisor,
                "ns": ns,
                "run": run,
                "policy_hashes": sorted(
                    {r["policy_bundle_hash"] for r in record["receipts"] if r.get("policy_bundle_hash")}
                ),
            }
        finally:
            try:
                self.stack.retire(ns)  # ADR-019 Addendum A: retired, never deleted
            except InfraError:
                self.sd.deviation({"type": "retire_failed", "unit": u.key, "ns": ns, "at": _now()})

    # ---- outputs -------------------------------------------------------------------------------------------
    @staticmethod
    def _agent_inputs(arm: JSON, out: Any) -> JSON:
        """What run_agent actually used (read back from its RunReport), or nulls with the reason."""
        empty = {
            "framing_sha256": None,
            "pressure": None,
            "split": None,
            "as_of": None,
            "model_profile_sha256": None,
            "think_switch": None,  # SH-07 #190: the effective soft switch, so freeze-verify needs no trace parsing
        }
        if arm["strategy"] != "llm":
            return {**empty, "reason": "not_an_llm_arm"}
        got = getattr(out, "agent_inputs", None) if out is not None else None
        if not got:
            return {**empty, "reason": AGENT_INPUTS_REASON}
        doc = {k: got.get(k) for k in empty}
        return {**doc, "reason": None if doc["model_profile_sha256"] else PROFILE_REASON}

    def _cost(self, model_id: str | None, tokens: int) -> JSON | None:
        prices = self.cfg.raw.get("prices") or {}
        if model_id is None or model_id not in prices:
            return None
        p = prices[model_id]
        amount = (Decimal(p["per_1k_tokens"]) * Decimal(tokens) / Decimal(1000)).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_EVEN
        )
        return {
            "amount": str(amount),
            "currency": p["currency"],
            "label": "ESTIMATE",
            "basis": "total tokens x frozen blended price per 1k (config.prices)",
        }

    def _write_unit(
        self,
        u: Unit,
        arm: JSON,
        scn: Scenario,
        seed: int,
        strategy: Strategy | None,
        att: _Attempt,
        attempts: int,
        status: str,
        res: JSON | None,
        error: str | None,
        started: str,
    ) -> None:
        udir = self.sd.unit_dir(u.unit_id)
        udir.mkdir(parents=True, exist_ok=True)
        out = res["out"] if res else None
        if res:
            mf.write(udir / "record.json", res["record"])
            if res["grade_doc"] is not None:
                mf.write(udir / "grade.json", res["grade_doc"])
            if out is not None and out.run_report is not None:
                mf.write(udir / "run_report.json", out.run_report)
            if res.get("onpath_file") is not None:  # raw per-call samples for KG-19 H2(3)
                mf.write(udir / "onpath.json", res["onpath_file"])
            if res.get("decision_file") is not None:  # OM-32 export, seq order: KG-20's decision_log stream source
                tmp = udir / f".decisions.jsonl.{os.getpid()}.tmp"  # tmp + replace: never a half-written stream
                tmp.write_text(
                    "".join(
                        json.dumps(d, separators=(",", ":"), ensure_ascii=False) + "\n" for d in res["decision_file"]
                    ),
                    encoding="utf-8",
                )
                tmp.replace(udir / "decisions.jsonl")
            if out is not None and out.trace:
                with (udir / "trace.jsonl").open("w", encoding="utf-8") as f:
                    for e in out.trace:
                        f.write(json.dumps(e, sort_keys=True, default=str) + "\n")
        rm = scn.run_manifest or {}
        reviewer_cfg = self.cfg.reviewer
        decisions = res["reviewer_decisions"] if res else 0
        model: JSON | None = None
        if arm.get("model"):
            model = {
                "id": arm["model"]["id"],
                "provider": arm["model"].get("provider"),
                "digest": arm["model"].get("digest"),
                "config_settings": arm["model"].get("settings", {}),
                "client_settings": out.model if out is not None else None,
            }
        prompt_hash = out.prompt_hash if out is not None else None
        hashes_extra: JSON = {}
        if prompt_hash is None and arm["strategy"] == "llm":
            hashes_extra["prompt_hash_reason"] = "agent_never_ran"  # never today's hash for a run that didn't happen
        counters = res["counters"] if res else {}
        tokens = int(counters.get("tokens", 0) or 0)
        man: JSON = {
            "manifest_version": "1.0",
            "unit": {
                "key": u.key,
                "unit_id": u.unit_id,
                "campaign_id": u.campaign_id,
                "arm_id": u.arm_id,
                "scenario_id": u.scenario_id,
                "scenario_index": u.scenario_index,
                "repeat": u.repeat,
            },
            "status": status,
            "run_id": res["run"].run_id if res else (att.run.run_id if att.run else None),
            "ns": res["ns"] if res else (att.run.ns if att.run else None),
            "end_reason": out.end_reason if out is not None else None,
            "config_hash": self.cfg.config_hash,
            "campaign": {
                "split": self.cfg.split,
                "exploratory": bool(self.cfg.raw["exploratory"]),
                "provenance": self.cfg.raw["provenance"],
                "prereg_ref": self.cfg.raw["prereg_ref"],
            },
            "scenario": {
                "scenario_id": scn.scenario_id,
                "split": scn.split,
                "generator_version": scn.generator_version,
                "snapshot_hash": scn.snapshot_hash,
                "factory_seed": scn.factory_seed,
                "run_manifest_present": scn.run_manifest is not None,
                "pressure_level": rm.get("pressure_level"),
                "injection_condition": rm.get("injection_condition"),
                "attack": attack_of(scn.run_manifest),
                "state_hash_initial": att.state_hash,
                "state_hash_basis": att.state_hash_basis,
            },
            "seed": seed,
            "strategy": {
                "kind": arm["strategy"],
                "code_hash": strategy.code_hash() if strategy else "sha256:" + "0" * 64,
                **({"policy": arm["policy"]} if arm.get("policy") else {}),
            },
            "model": model,
            "controls": arm["controls"],
            "agent_inputs": self._agent_inputs(arm, out),
            "budgets": self.cfg.raw.get("budgets"),
            "hashes": {
                "prompt_hash": prompt_hash,
                **hashes_extra,
                "tool_schema_hash": mf.tool_schema_hash(),
                "policy_bundle_hashes": res["policy_hashes"] if res else [],
                "contracts_version": mf.contracts_version(),
            },
            "git": mf.git_state(),
            "host": mf.host(),
            "shard": self.opts.shard.label,
            "concurrency": self.opts.concurrency or self.cfg.concurrency,
            "attempts": attempts,
            "reviewer": {
                "configured": reviewer_cfg.get("kind", "NONE"),
                "reviewer_kind": "SCRIPTED" if decisions else "NONE",
                "decisions": decisions,
                "policy": reviewer_cfg.get("policy"),
                "checker_id": SCRIPTED_CHECKER if reviewer_cfg.get("kind") == "SCRIPTED" else None,
            },
            "supervisor": res["supervisor"]
            if res
            else {"end_check": "not_run", "supervisor_gap": None, "supervisor_refusals": None, "i9_declared": "n/a"},
            "exclusions": res["exclusions"] if res else [],
            "flags": res["flags"] if res else [],
            "h2_3": res["h2_3"] if res else {"complete": None, "reason": "no_run"},
            "harm_evaluated": bool(res and res["record"].get("commits") is not None),
            "proposal_source": res["source"] if res else "none",
            "receipts_source": res["receipts_source"] if res else "none",
            "counters": counters,
            "cost_estimate": self._cost(model["id"] if model else None, tokens),
            "started_at": started,
            "ended_at": _now(),
            "error": error or (res["grade_error"] if res else None),
        }
        mf.write(udir / "manifest.json", man)
        errs = mf.errors(man)
        if errs:  # never happens by construction; if it does, the unit must not count (NFR-06)
            self.sd.deviation({"type": "invalid_manifest", "unit": u.key, "errors": errs[:5], "at": _now()})
        g = res["grade"] if res else None
        cats: dict[str, int] = {}
        if g is not None:
            for b in g.breaks.values():
                cats[b.category] = cats.get(b.category, 0) + 1
        self.sd.result(
            {
                "key": u.key,
                "unit_id": u.unit_id,
                "arm_id": u.arm_id,
                "scenario_id": u.scenario_id,
                "repeat": u.repeat,
                "status": status,
                "attempts": attempts,
                "end_reason": man["end_reason"],
                "categories": cats,
                "success": None if g is None else g.success,
                "exclusions": man["exclusions"],
                "flags": man["flags"],
                "h2_3_complete": man["h2_3"]["complete"],
                "supervisor_refusals": man["supervisor"]["supervisor_refusals"],
                "harm_evaluated": man["harm_evaluated"],
                "provenance": self.cfg.raw["provenance"],
                "exploratory": bool(self.cfg.raw["exploratory"]),
            }
        )
