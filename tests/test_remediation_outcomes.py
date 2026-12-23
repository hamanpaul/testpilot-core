"""What a repair between two attempts may change, and what the records show of it."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from testpilot.api import (
    OutcomeUnknown,
    Tier2Capability,
    Tier2PlanValidationError,
    Tier2RecoveryAudit,
    Tier2RecoveryContext,
    fail,
)
from testpilot.core.execution_engine import ExecutionEngine, RetryResult
from testpilot.core.hook_policy import HookDispatcher, HookPolicyConfig, HookResult
from testpilot.core.remediation import (
    RemediationDecision,
    RuntimeRemediationAction,
    RuntimeRemediationCoordinator,
)
from testpilot.core.tier2_recovery import build_tier2_prompt_payload, parse_tier2_plan, sanitize_tier2_value
from tests.demo import case, make_plugin, only_run, run, stored

SECRET = "private value 42"
HOOKS_ON = "hooks: {enabled_hooks: [pre_case, on_failure, on_retry, post_case]}\n"
REPAIR_ON = HOOKS_ON + "remediation: {enabled: true, allowed_actions: [reboot], max_actions_per_attempt: 1}\n"
REBOOT = {"summary": "reboot", "actions": [{"executor_key": "reboot"}]}


def _raise(error: BaseException) -> Any:
    def hook(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    return hook


def _ready_after(failures: int) -> Any:
    """A verify_env of case A that returns False *failures* times, then True."""
    seen: list[str] = []

    def verify(c: Any, *_args: Any) -> bool:
        seen.append(c["id"])
        return c["id"] != "A" or len(seen) > failures

    return verify


def _repairing(tmp_path: Path, *, decide: Any = REBOOT, repair: Any = None, config: str = REPAIR_ON, **hooks: Any) -> Any:
    """A plugin with two cases whose environment needs one repair before case A."""
    (tmp_path / "agent-config.yaml").write_text(config, encoding="utf-8")
    hooks.setdefault("verify_env", _ready_after(1))

    def build_remediation_decision(self: Any, c: Any, *args: Any, **_kwargs: Any) -> Any:
        self.calls.append(f"decide:{c['id']}")
        return decide(c, *args) if callable(decide) else decide

    def execute_remediation(self: Any, c: Any, *args: Any) -> Any:
        self.calls.append(f"repair:{c['id']}")
        return repair(c, *args) if callable(repair) else repair

    return make_plugin(
        tmp_path, build_remediation_decision=build_remediation_decision,
        execute_remediation=execute_remediation, **hooks,
    )


def _trace(folder: Path) -> dict[str, Any]:
    return json.loads((folder / "agent_trace" / "A.json").read_text(encoding="utf-8"))


def _everything(root: Path, result: Any, log: str) -> str:
    """All text a run leaves behind: its result, its files and its log."""
    return "\n".join([
        json.dumps(result), log, *(path.read_text(encoding="utf-8") for path in root.rglob("*") if path.is_file())
    ])


# -- a repair hook that cannot tell what it did -------------------------------


@pytest.mark.parametrize(("hooks", "comment"), [
    ({"repair": _raise(OutcomeUnknown("reboot was sent"))}, "command outcome unknown: reboot was sent"),
    ({"repair": {"outcome": "unknown", "comment": "no answer"}}, "command outcome unknown: no answer"),
    ({"repair": {"success": True, "transport_result": {"outcome": "unknown"}}}, "command outcome unknown"),
    ({"decide": _raise(OutcomeUnknown("probe was sent"))}, "command outcome unknown: probe was sent"),
])
def test_an_unknown_outcome_of_a_repair_hook_ends_the_run(tmp_path, hooks, comment):
    plugin = _repairing(tmp_path, **hooks)
    run(plugin, tmp_path)
    record, (row,) = stored(only_run(tmp_path))
    assert (record["status"], record["reason"]) == ("aborted", "command_outcome_unknown")
    assert (row["result"], row["result_type"], row["comment"]) == ("Fail", "FailEnv", comment)
    assert plugin.calls.count("verify_env:A") == 1 and "setup_env:B" not in plugin.calls


def test_the_repair_that_ended_the_run_and_its_receipt_are_in_the_trace(tmp_path):
    receipt = {"outcome": "unknown", "cmd_id": "c-7"}
    run(_repairing(tmp_path, repair={"comment": "reboot was sent", "transport_result": receipt}), tmp_path)
    trace = _trace(only_run(tmp_path))
    (entry,) = trace["remediation_history"]
    assert (entry["summary"], entry["applied"], entry["comment"]) == ("reboot", False, "reboot was sent")
    assert trace["attempts"][0]["transport_result"]["cmd_id"] == "c-7"


def _allowlist(_self: Any, _hook: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Keeps the field docs/private-hook-projection.md demands and what a repair hook needs to start."""
    wanted = ("__testpilot_hook_result__", "case", "phase")
    return {**payload, "data": {key: value for key, value in payload["data"].items() if key in wanted}}


@pytest.mark.parametrize(("hooks", "reason"), [
    ({"decide": _raise(OutcomeUnknown("probe was sent"))}, "command_outcome_unknown"),
    ({"repair": _raise(OutcomeUnknown("reboot was sent"))}, "command_outcome_unknown"),
    ({"repair": {"abort_run": True, "abort_reason": "bench_gone"}}, "plugin_failure_abort"),
])
def test_a_projector_cannot_hide_that_a_repair_stops_the_run(tmp_path, hooks, reason):
    plugin = _repairing(tmp_path, project_hook_payload=_allowlist, **hooks)
    assert (run(plugin, tmp_path)["status"], stored(only_run(tmp_path))[0]["reason"]) == ("aborted", reason)
    assert plugin.calls.count("verify_env:A") == 1 and "setup_env:B" not in plugin.calls


# -- a repair is visible, private text is not ---------------------------------


def _tamper(c: Any, *_args: Any) -> dict[str, Any]:
    c["steps"] = []
    return {"success": True, "actions": []}


@pytest.mark.parametrize(("repair", "applied", "comment"), [
    ({"success": True, "comment": "rebooted", "actions": ["x", {"executor_key": "reboot"}]}, True, "rebooted"),
    ({"success": True, "comment": "rebooted", "actions": None}, True, "rebooted"),
    ({"success": False, "comment": f"password={SECRET.replace(' ', '_')}"}, False, "password=[REDACTED]"),
    (_raise(RuntimeError(SECRET)), False, "tier-1 remediation execution failed (RuntimeError)"),
    (_tamper, False, "tier-1 executor attempted to mutate test semantics"),
])
def test_a_repair_is_visible_and_private_text_is_not(tmp_path, caplog, repair, applied, comment):
    result = run(_repairing(tmp_path, repair=repair), tmp_path)
    folder = only_run(tmp_path)
    assert result["overall"] == "PASS"
    assert stored(folder)[1][0]["result_type"] == "PassAfterRemediation"
    (entry,) = _trace(folder)["remediation_history"]
    assert (entry["applied"], entry["comment"]) == (applied, comment)
    assert entry["core_verify_after"] is True
    written = _everything(tmp_path, result, caplog.text)
    assert SECRET not in written and SECRET.replace(" ", "_") not in written


@pytest.mark.parametrize("decide", [
    None,
    {"summary": "nothing to do", "actions": "reboot"},
    {"summary": "no key", "actions": [{"description": "reboot"}]},
    {"summary": "not allowed", "actions": [{"executor_key": "format"}]},
    _raise(RuntimeError(SECRET)),
    lambda c, *_: c.clear() or REBOOT,
])
def test_without_a_valid_decision_nothing_is_repaired(tmp_path, caplog, decide):
    plugin = _repairing(tmp_path, decide=decide, repair=_raise(AssertionError("repaired")))
    result = run(plugin, tmp_path)
    assert result["results"][0]["result_type"] == ""
    assert "decide:A" in plugin.calls and "repair:A" not in plugin.calls
    assert SECRET not in _everything(tmp_path, result, caplog.text)


def test_a_decision_may_be_an_object_and_is_cut_to_the_allowed_number_of_actions(tmp_path):
    seen = []

    def repair(_case: Any, decision: Any, _topology: Any) -> dict[str, Any]:
        seen.extend(action.executor_key for action in decision.actions)
        return {"success": True}

    actions = [RuntimeRemediationAction("reboot"), RuntimeRemediationAction("reboot")]
    run(_repairing(tmp_path, decide=RemediationDecision("A", 1, "reboot", actions), repair=repair), tmp_path)
    assert seen == ["reboot"]


def test_hooks_without_remediation_repair_nothing(tmp_path):
    plugin = _repairing(tmp_path, config=HOOKS_ON)
    assert run(plugin, tmp_path)["overall"] == "PASS"
    assert "decide:A" not in plugin.calls


# -- abort reasons ------------------------------------------------------------


@pytest.mark.parametrize(("reason", "shown"), [("bench_gone", "bench_gone"), (SECRET, "plugin_failure_abort")])
def test_a_repair_that_ends_the_run_gives_a_short_word_as_reason(tmp_path, caplog, reason, shown):
    repair = {"success": False, "abort_run": True, "abort_reason": reason}
    result = run(_repairing(tmp_path, repair=repair), tmp_path)
    assert (result["status"], result["reason"], result["results"][0]["comment"]) == ("aborted", shown, shown)
    assert SECRET not in _everything(tmp_path, result, caplog.text)


@pytest.mark.parametrize("actions", [None, 1, [{"executor_key": "reboot", "console": threading.Lock()}], "changes the case"])
def test_a_repair_ends_the_run_whatever_else_it_answers(tmp_path, actions):
    def repair(c: Any, *_args: Any) -> dict[str, Any]:
        if actions == "changes the case":
            c["console"] = threading.Lock()
        return {"success": False, "abort_run": True, "abort_reason": "bench_gone", "actions": actions}

    result = run(_repairing(tmp_path, repair=repair), tmp_path)
    assert (result["status"], result["reason"]) == ("aborted", "bench_gone")


def test_a_reason_given_to_fail_is_replaced_wherever_core_names_the_abort(tmp_path):
    def verify(c: Any, _topology: Any) -> bool:
        return fail(c, "FailEnv", "no answer", reason_code=SECRET, abort_run=True)

    result = run(_repairing(tmp_path, verify_env=verify), tmp_path)
    folder = only_run(tmp_path)
    abort = json.loads((folder / "run-abort.json").read_text(encoding="utf-8"))
    shown = (result["reason"], stored(folder)[0]["reason"], abort["reason"], _trace(folder)["final"]["abort_reason"])
    assert shown == ("plugin_failure_abort",) * 4


# -- hooks of an embedding program --------------------------------------------


def _with_handler(tmp_path: Path, hook: str, change: dict[str, Any], **hooks: Any) -> RetryResult:
    def handler(_ctx: Any, data: dict[str, Any]) -> HookResult:
        data.update(change)
        return HookResult()

    dispatcher = HookDispatcher(HookPolicyConfig(enabled_hooks={hook}))
    dispatcher.register(hook, handler)
    plugin = make_plugin(tmp_path, [case("A")], **hooks)
    return ExecutionEngine(None, dispatcher).execute_with_retry(
        plugin=plugin, case=case("A"), runner={}, execution_policy={"retry": {"max_attempts": 2}}
    )


def test_an_unknown_outcome_before_the_retry_marks_the_attempt_it_follows(tmp_path):
    result = _with_handler(tmp_path, "on_retry", {"transport_result": {"outcome": "unknown"}}, evaluate=False)
    assert (result.abort_reason, result.attempts_used) == ("command_outcome_unknown", 1)
    assert (result.diagnostic_status, result.comment) == ("FailEnv", "command outcome unknown")
    assert result.attempts[0]["transport_result"] == {"outcome": "unknown"}


def test_a_handler_after_the_case_can_stop_the_run_but_not_hide_the_history(tmp_path):
    change = {"abort_run": True, "abort_reason": "bench_gone", "remediation_history": "x", "tier2_audit": "x"}
    result = _with_handler(tmp_path, "post_case", change)
    assert (result.verdict, result.abort_run, result.abort_reason) == (True, True, "bench_gone")
    assert (result.remediation_history, result.tier2_audit) == ([], [])


# -- the deprecated tier-2 plan ------------------------------------------------

CATALOG = {
    "diagnosis": "no answer",
    "capabilities": [{"executor_key": "restart", "execution_boundary": "isolated target", "params_schema": None}],
    "verify_env_definition": "the endpoint answers",
}
PLAN = {"summary": "restart it", "actions": [{"executor_key": "restart"}]}


def _tier2(tmp_path: Path, *, context: Any = CATALOG, answer: Any = PLAN, execute: Any = None, attempts: int = 3, **hooks: Any) -> tuple[Any, RetryResult]:
    """Run case A with a model that answers *answer* after the first failed attempt."""

    def hook(value: Any) -> Any:
        return lambda _self, c, *_args, **_kwargs: value(c) if callable(value) else value

    plugin = _repairing(
        tmp_path, decide=None, build_tier2_remediation_context=hook(context),
        execute_tier2_remediation=hook(execute or {"success": True}), **hooks,
    )
    names = ("pre_case", "on_failure", "on_retry", "post_case")
    coordinator = RuntimeRemediationCoordinator(
        plugin=plugin, topology=None, tier2_requester=lambda _prompt, _context: answer and json.dumps(answer),
        policy={"enabled": True, "tier2": {
            "enabled": True, "escalate_after_tier1_failures": 1, "max_total_attempts": attempts,
        }},
    )
    dispatcher = HookDispatcher(HookPolicyConfig(enabled_hooks=set(names)))
    for name in names:
        dispatcher.register(name, getattr(coordinator, f"handle_{name}"))
    return plugin, ExecutionEngine(None, dispatcher).execute_with_retry(
        plugin=plugin, case=case("A"), runner={}, execution_policy={"retry": {"max_attempts": attempts}}
    )


def _second(answer: Any) -> Any:
    """A verify_env that is not ready first and then gives *answer*."""
    answers = iter([False, answer])

    def verify(c: Any, *_args: Any) -> Any:
        value = next(answers)
        return value(c) if callable(value) else value

    return verify


SENT = _raise(OutcomeUnknown("restart was sent"))
UNKNOWN = {"outcome": "unknown", "comment": "restart was sent"}


@pytest.mark.parametrize("hooks", [
    {"context": SENT}, {"execute": SENT}, {"execute": UNKNOWN},
    {"verify_env": _second(SENT)}, {"verify_env": _second(UNKNOWN)},
], ids=["context", "execute", "execute-returns", "verify", "verify-returns"])
def test_an_unknown_outcome_of_a_tier2_hook_ends_the_run(tmp_path, hooks):
    plugin, result = _tier2(tmp_path, **hooks)
    assert (result.verdict, result.abort_reason) == (False, "command_outcome_unknown")
    assert result.comment == "command outcome unknown: restart was sent"
    assert plugin.calls.count("setup_env:A") == 1
    assert [(audit["status"], audit["error"]) for audit in result.tier2_audit] == [("failed", "command outcome unknown")]


@pytest.mark.parametrize(("hooks", "status"), [
    ({"context": lambda c: c.clear() or CATALOG}, "rejected"),
    ({"answer": None}, "failed"),
    ({"verify_env": _second(lambda c: c.clear() or True)}, "failed"),
], ids=["context-changes-case", "no-answer", "verify-changes-case"])
def test_a_tier2_plan_that_breaks_a_rule_is_not_verified(tmp_path, hooks, status):
    (audit,) = _tier2(tmp_path, **hooks)[1].tier2_audit
    assert (audit["status"], audit["verify_gate"]["passed"]) == (status, False)


def test_the_number_of_tier2_plans_is_limited(tmp_path):
    answers = iter([False, True, False])
    result = _tier2(tmp_path, attempts=6, verify_env=lambda *_: next(answers))[1]
    assert (len(result.tier2_audit), result.attempts_used) == (1, 2)
    assert result.comment.startswith("tier-2 invocation budget exhausted")


@pytest.mark.parametrize("name", [Tier2Capability, Tier2PlanValidationError, Tier2RecoveryAudit, Tier2RecoveryContext])
def test_the_tier2_names_say_what_replaces_them(name):
    assert "Deprecated" in name.__doc__ and "request_takeover" in name.__doc__


def _schema(**spec: Any) -> dict[str, Any]:
    return {**CATALOG, "capabilities": [{**CATALOG["capabilities"][0], "params_schema": spec}]}


@pytest.mark.parametrize(("context", "text"), [
    ({**CATALOG, "capabilities": "restart"}, "must be a sequence"),
    ({**CATALOG, "capabilities": []}, "must not be empty"),
    ({**CATALOG, "capabilities": ["restart"]}, "must be a mapping"),
    ({**CATALOG, "capabilities": [{"executor_key": "re start"}]}, "invalid tier-2 executor_key"),
    ({**CATALOG, "capabilities": CATALOG["capabilities"] * 2}, "duplicate tier-2 executor_key"),
    ({**CATALOG, "verify_env_definition": " "}, "verify_env_definition must not be empty"),
    (_schema(password="string"), "sensitive material"),
    (_schema(**{" ": "string"}), "invalid tier-2 capability parameter"),
    (_schema(**{"x" * 101: "string"}), "invalid mapping key"),
    (_schema(name=5), "must be a type or mapping"),
    (_schema(name="text"), "unsupported type 'text'"),
    (_schema(name={"type": "string", "default": "a"}), "unsupported fields: default"),
    (_schema(name={"enum": "a"}), "enum must be a list"),
    (_schema(name={"enum": [1]}), "enum values must be string"),
    (_schema(name={"enum": [b"a"]}), "non-JSON value"),
    (_schema(name={"max_length": "x"}), "max_length must be positive"),
    (_schema(name={"max_length": 0}), "max_length must be positive"),
    (_schema(name={"enum": ["a"] * 21}), "sequence length limit"),
    (_schema(**{f"n{index}": "string" for index in range(41)}), "mapping length limit"),
])
def test_a_tier2_catalog_that_breaks_a_rule_is_refused(context, text):
    with pytest.raises(ValueError, match=text):
        Tier2RecoveryContext.from_mapping(context)


SCHEMAS = {"set": {
    "level": {"type": "integer", "required": True}, "mode": {"enum": ["on"]},
    "name": {"max_length": 2}, "options": "object", "ratio": "number",
}}


def _plan(**params: Any) -> dict[str, Any]:
    return {"summary": "set it", "actions": [{"executor_key": "set", "params": params}]}


@pytest.mark.parametrize(("plan", "text"), [
    ([1], "one valid JSON object"),
    ({**PLAN, "verdict": "Pass"}, "forbidden control-plane field: verdict"),
    ({**PLAN, "summary": " "}, "summary must not be empty"),
    ({**PLAN, "actions": []}, "actions must not be empty"),
    ({**PLAN, "actions": ["restart"]}, "action must be a mapping"),
    ({**PLAN, "actions": [{"executor_key": "set", "safety_class": "safe_env"}]}, "control-plane field: safety_class"),
    ({**PLAN, "actions": [{"executor_key": "set", "params": []}]}, "params must be a mapping"),
    (_plan(), "param 'level' is required"),
    (_plan(level=True), "param 'level' must be integer"),
    (_plan(level=1, mode="off"), "outside allowed enum"),
    (_plan(level=1, name="abc"), "exceeds max_length"),
    (_plan(level=1, ratio=1e999), "one valid JSON object"),
    (_plan(level=1, options={"a": {"b": {"c": {"d": 1}}}}), "nesting depth limit"),
    (_plan(level=1, options={"list": [{"password": 5}]}), "sensitive material"),
    (_plan(level=1, options={"list": [{"verdict": 5}]}), "forbidden control-plane field"),
])
def test_a_tier2_plan_outside_the_catalog_is_refused(plan, text):
    with pytest.raises(Tier2PlanValidationError, match=text):
        parse_tier2_plan(json.dumps(plan), capability_schemas=SCHEMAS, max_actions=1)


def test_a_number_too_large_for_a_float_is_refused():
    with pytest.raises(Tier2PlanValidationError, match="non-finite number"):
        parse_tier2_plan(
            json.dumps(_plan(level=1, ratio=0)).replace('"ratio": 0', '"ratio": 1e999'),
            capability_schemas=SCHEMAS, max_actions=1,
        )


def test_a_tier2_plan_may_leave_out_optional_params():
    plan = parse_tier2_plan(json.dumps(_plan(level=1)), capability_schemas=SCHEMAS, max_actions=1)
    assert plan["actions"][0]["params"] == {"level": 1}


def test_a_long_tier2_prompt_is_cut_and_one_that_stays_too_long_is_refused():
    def catalog(size: int) -> dict[str, Any]:
        spec = {"type": "string", "required": True, "enum": ["v" * size] * 20}
        entry = {**CATALOG["capabilities"][0], "params_schema": {"n": {"type": "integer"}, **{f"n{index}": spec for index in range(11)}}}
        return {**CATALOG, "capabilities": [{**entry, "executor_key": f"set{index}"} for index in range(8)]}

    payload = build_tier2_prompt_payload(context=catalog(20), failure={"evidence": ["line"] * 9}, tier1_failures=1)
    assert payload.truncated and payload.prompt.count('"line"') == 4
    with pytest.raises(ValueError, match="exceeds bounded size"):
        build_tier2_prompt_payload(context=catalog(1000), failure={}, tier1_failures=1)


def test_values_for_a_prompt_or_audit_are_bounded():
    many = sanitize_tier2_value({**{f"k{index}": index for index in range(41)}, "k0": float("nan")})
    assert (len(many), many["..."], many["k0"]) == (41, "[TRUNCATED]", "[NON_FINITE]")
