"""What one attempt makes of the answers of a plugin."""

from __future__ import annotations

from collections.abc import Mapping
import enum
import json
import threading
from typing import Any

import pytest

from testpilot.api import OutcomeUnknown, fail, step_command_lines
from testpilot.core.execution_engine import ExecutionEngine
from testpilot.core.hook_policy import HookDispatcher, HookPolicyConfig, HookResult
from testpilot.core.results import round_class
from testpilot.takeover import TakeoverResult
from tests.demo import case, make_plugin, only_run, run, stored

GATES = ("setup_env", "verify_env", "evaluate")
HOOKS = (*GATES, "execute_step", "teardown")


def _raise(error: BaseException) -> Any:
    def hook(*_args: Any) -> Any:
        raise error

    return hook


def _trace(folder: Any, case_id: str = "A") -> dict[str, Any]:
    return json.loads((folder / "agent_trace" / f"{case_id}.json").read_text(encoding="utf-8"))


def _attempt(plugin: Any, takeover: Any = None, *, attempts: int = 1, dispatcher: Any = None, **policy: Any) -> Any:
    """Run the first case of *plugin* with the engine alone."""
    return ExecutionEngine(None, dispatcher, takeover).execute_with_retry(
        plugin=plugin, case=plugin.discover_cases()[0], runner={},
        execution_policy={"retry": {"max_attempts": attempts}, **policy},
    )


# -- verdict and failure type -------------------------------------------------


def _without_comment(value: Any) -> Any:
    def project(_self: Any, _hook: str, payload: dict[str, Any]) -> dict[str, Any]:
        if "comment" in payload["data"]:
            payload["data"]["comment"] = value
        return payload

    return project


def test_a_failed_step_is_never_a_pass_even_without_a_comment(tmp_path):
    plugin = make_plugin(
        tmp_path, [case("A")], execute_step={"success": False, "output": "no answer"},
        project_hook_payload=_without_comment(""),
    )
    result = run(plugin, tmp_path)
    assert result["overall"] == "FAIL"
    assert "evaluate:A" not in plugin.calls
    assert stored(only_run(tmp_path))[1][0]["result"] == "Fail"


def test_a_comment_the_plugin_withdraws_does_not_come_back(tmp_path):
    plugin = make_plugin(
        tmp_path, [case("A")], evaluate=lambda c, _r: fail(c, "FailTest", "private value 42"),
        project_hook_payload=_without_comment(None),
    )
    run(plugin, tmp_path)
    assert stored(only_run(tmp_path))[1][0]["comment"] == "failed after 2/2 attempts"


@pytest.mark.parametrize(("hook", "answer", "result_type", "comment"), [
    ("setup_env", False, "FailEnv", "setup_env failed"),
    ("verify_env", False, "FailEnv", "env_verify gate failed"),
    ("execute_step", {"success": False}, "FailTest", "step failed: s"),
    ("evaluate", False, "FailTest", "pass_criteria not satisfied"),
    ("evaluate", _raise(ValueError("boom")), "Inconclusive", "exception: boom"),
])
def test_a_failure_gets_the_type_of_its_phase_and_a_second_attempt(tmp_path, hook, answer, result_type, comment):
    run(make_plugin(tmp_path, [case("A")], **{hook: answer}), tmp_path)
    (row,) = stored(only_run(tmp_path))[1]
    assert (row["result"], row["result_type"], row["attempts_used"]) == ("Fail", result_type, 2)
    assert row["comment"] == f"{comment} (failed after 2/2 attempts)"


@pytest.mark.parametrize("result_type", ["FailTest", "FailEnv", "FailConfig", "Inconclusive"])
def test_fail_gives_the_type_and_the_comment(tmp_path, result_type):
    def step(c: Any, *_args: Any) -> dict[str, Any]:
        return {"success": fail(c, result_type, "limit missing")}

    run(make_plugin(tmp_path, [case("A")], execute_step=step), tmp_path)
    (row,) = stored(only_run(tmp_path))[1]
    assert (row["result_type"], row["comment"]) == (result_type, "limit missing (failed after 2/2 attempts)")


def test_what_the_first_attempt_said_does_not_describe_the_second(tmp_path):
    def setup(c: Any, _topology: Any) -> bool:
        return c["_attempt_index"] == 2 or fail(c, "FailEnv", "not ready")

    run(make_plugin(tmp_path, [case("A")], setup_env=setup, evaluate=False), tmp_path)
    assert stored(only_run(tmp_path))[1][0]["result_type"] == "FailTest"


def test_a_probe_that_recovered_does_not_describe_the_test_failure(tmp_path):
    def setup(c: Any, _topology: Any) -> bool:
        fail(c, "FailEnv", "first probe failed")
        return True

    run(make_plugin(tmp_path, [case("A")], setup_env=setup, evaluate=False), tmp_path)
    (row,) = stored(only_run(tmp_path))[1]
    assert row["result_type"] == "FailTest"
    assert "first probe" not in row["comment"]


@pytest.mark.parametrize(("types", "passed", "expected"), [
    (["FailEnv", "FailTest", "Inconclusive"], False, "FailTest"),
    (["Inconclusive", "FailConfig", "FailEnv"], False, "FailEnv"),
    ([""], True, "Pass"),
])
def test_a_round_counts_as_its_most_telling_failure(types, passed, expected):
    rows = [{"result": "Pass" if passed else "Fail", "result_type": kind} for kind in types]
    assert round_class(rows, passed) == expected


class _Unprintable(Exception):
    def __str__(self) -> str:
        return self.args[0]  # type: ignore[no-any-return]


@pytest.mark.parametrize("hook", ["verify_env", "execute_step"])
def test_an_exception_that_cannot_be_printed_fails_only_its_case(tmp_path, hook):
    def broken(c: Any, *_args: Any) -> Any:
        if c["id"] == "A":
            raise _Unprintable(b"bytes")
        return {"success": True} if hook == "execute_step" else True

    run(make_plugin(tmp_path, **{hook: broken}), tmp_path)
    failed, passed = stored(only_run(tmp_path))[1]
    assert failed["comment"].startswith("exception: _Unprintable")
    assert passed["result"] == "Pass"


# -- contract violations ------------------------------------------------------


@pytest.mark.parametrize(("hooks", "fields", "text"), [
    ({"setup_env": 1}, {}, "setup_env must return True or False, got int"),
    ({"verify_env": None}, {}, "verify_env must return True or False, got NoneType"),
    ({"verify_env": {"success": False}}, {}, "verify_env must return True or False, got dict"),
    ({"evaluate": "no"}, {}, "evaluate must return True or False, got str"),
    ({"execute_step": "ok"}, {}, "execute_step must return a mapping, got str"),
    ({"execute_step": {"output": "o"}}, {}, "execute_step result has no 'success' key"),
    ({"execute_step": {"success": "no"}}, {}, "execute_step result 'success' must be True or False, got str"),
    ({"execute_step": {"success": True, "outcome": "unkown"}}, {},
     "execute_step result 'outcome' must be 'completed' or 'unknown', got 'unkown'"),
    ({"setup_env": lambda c, _t: fail(c, "Banana", "x")}, {},
     "fail result_type must be one of FailTest, FailEnv, FailConfig, Inconclusive, got 'Banana'"),
    ({"setup_env": lambda c, _t: fail(c, "FailEnv", "x", skip_teardown=True)}, {},
     "fail skip_teardown needs abort_run=True: no case may start on a bench left as it is"),
    ({}, {"steps": "x"}, "case 'steps' must be a list, got str"),
    ({}, {"steps": ["x"]}, "case step must be a mapping, got str"),
    ({}, {"steps": [{"id": "s"}, {"id": "s"}]}, "case has two steps with id 's'"),
])
def test_an_answer_outside_the_contract_fails_once_and_the_run_goes_on(tmp_path, hooks, fields, text):
    plugin = make_plugin(tmp_path, [case("A", **fields), case("B")], **hooks)
    run(plugin, tmp_path)
    row = stored(only_run(tmp_path))[1][0]
    assert (row["result"], row["result_type"], row["attempts_used"]) == ("Fail", "FailConfig", 1)
    assert row["comment"] == f"plugin_contract_invalid: {text}"
    assert plugin.calls.count("teardown:A") == 1
    assert "setup_env:B" in plugin.calls


def test_a_step_that_breaks_the_contract_keeps_its_command(tmp_path):
    run(make_plugin(tmp_path, [case("A")], execute_step="ok"), tmp_path)
    (attempt,) = _trace(only_run(tmp_path))["attempts"]
    assert (attempt["commands"], attempt["outputs"]) == (["x"], [""])


@pytest.mark.parametrize("word, result_type", [
    ("environment", "FailEnv"), ("session", "FailEnv"), ("configuration", "FailConfig"), ("config", "FailConfig"),
    ("test", "FailTest"), ("semantic", "FailTest"), ("other", "Inconclusive"),
    ("", "FailEnv"), ("inconclusive", "FailEnv"),  # no category: the type of the phase
])
def test_every_category_word_of_an_old_style_failure_has_its_type(tmp_path, word, result_type):
    def verify(c, _topology):
        c["_last_failure"] = {"case_id": c["id"], "attempt_index": c["_attempt_index"], "category": word}
        return False

    run(make_plugin(tmp_path, [case("A")], verify_env=verify), tmp_path)
    assert stored(only_run(tmp_path))[1][0]["result_type"] == result_type


# -- unknown outcome ----------------------------------------------------------


def _receipt(c: Any, *_args: Any) -> bool:
    c["_last_failure"] = {
        "case_id": c["id"], "attempt_index": c["_attempt_index"], "metadata": {"outcome": "unknown"},
    }
    return False


class _HiddenReceipt(RuntimeError):
    @property
    def transport_result(self) -> Any:
        raise AttributeError("the receipt is gone")


UNKNOWN = {"success": False, "outcome": "unknown"}


@pytest.mark.parametrize("hooks", [
    *({hook: UNKNOWN} for hook in (*GATES, "execute_step")),
    *({hook: _receipt} for hook in (*GATES, "execute_step")),
    {"execute_step": {"success": True, "outcome": " Accepted "}},
    {"execute_step": {"success": False, "outcome": "ambiguous"}},
    {"execute_step": {"success": False, "outcome": enum.StrEnum("Outcome", {"U": "unknown"}).U}},
    {"execute_step": {"success": True, "transport_result": {"status": "accepted"}}},
    {"execute_step": _raise(_HiddenReceipt())},
])
def test_an_unknown_outcome_ends_the_run_without_retry_or_teardown(tmp_path, hooks):
    plugin = make_plugin(tmp_path, [case(1), case(2)], **hooks)
    run(plugin, tmp_path)
    record, (row,) = stored(only_run(tmp_path))
    assert (record["status"], record["reason"]) == ("aborted", "command_outcome_unknown")
    assert (row["result"], row["result_type"], row["attempts_used"]) == ("Fail", "FailEnv", 1)
    assert row["comment"].startswith("command outcome unknown")
    assert "teardown:1" not in plugin.calls and "setup_env:2" not in plugin.calls


@pytest.mark.parametrize("hook", HOOKS)
def test_any_hook_can_say_that_the_outcome_is_unknown_and_why(tmp_path, hook):
    plugin = make_plugin(tmp_path, **{hook: _raise(OutcomeUnknown("reset was sent"))})
    run(plugin, tmp_path)
    record, (row,) = stored(only_run(tmp_path))
    assert (record["reason"], row["result_type"]) == ("command_outcome_unknown", "FailEnv")
    assert row["comment"] == "command outcome unknown: reset was sent"
    assert plugin.run_pipeline(case("A"), None)["verdict"] is False


@pytest.mark.parametrize("hook", [*GATES, "execute_step"])
@pytest.mark.parametrize("answer", ["error", None, True])
def test_an_unknown_outcome_counts_before_the_type_of_the_answer(tmp_path, hook, answer):
    plugin = make_plugin(tmp_path, **{hook: lambda c, *_: _receipt(c) or answer})
    run(plugin, tmp_path)
    assert stored(only_run(tmp_path))[0]["reason"] == "command_outcome_unknown"
    assert "teardown:A" not in plugin.calls


def test_an_unknown_outcome_needs_no_reason(tmp_path):
    run(make_plugin(tmp_path, teardown=_raise(OutcomeUnknown())), tmp_path)
    assert stored(only_run(tmp_path))[1][0]["comment"] == "command outcome unknown"


def test_the_type_given_before_an_unknown_outcome_does_not_count(tmp_path):
    def step(c: Any, *_args: Any) -> Any:
        fail(c, "FailTest", "limit missed")
        raise OutcomeUnknown("reset was sent")

    run(make_plugin(tmp_path, execute_step=step), tmp_path)
    assert stored(only_run(tmp_path))[1][0]["result_type"] == "FailEnv"


def test_the_same_words_without_the_marker_say_nothing(tmp_path):
    words = {"status": "accepted", "ambiguous": True, "partial": True, "cmd_id": "1", "transport": "ssh"}
    answer = {"success": True, "output": "outcome: unknown", "metadata": words, "result": words, **words}
    assert run(make_plugin(tmp_path, execute_step=answer), tmp_path)["overall"] == "PASS"


# -- abort and teardown -------------------------------------------------------


def _keep_lock(c: Any, *_args: Any) -> bool:
    c["_monitor"] = threading.Lock()  # a process, a socket and a log file hold one too
    return True


@pytest.mark.parametrize("hooks", [
    {"setup_env": _keep_lock},
    {"execute_step": lambda *_: {"success": True, "output": "o", "readers": [threading.Lock()]}},
])
def test_a_handle_in_the_case_or_a_step_result_costs_neither_the_reason_nor_the_teardown(tmp_path, hooks):
    plugin = make_plugin(tmp_path, **hooks, evaluate=lambda c, *_: fail(c, "FailTest", "wrong answer"))
    result = run(plugin, tmp_path)
    assert [row["comment"] for row in result["results"]] == ["wrong answer (failed after 2/2 attempts)"] * 2
    assert plugin.calls.count("teardown:A") == 2


@pytest.mark.parametrize(("teardown", "why"), [
    ({"status": "failed", "reason_code": "outlet_still_on", "comment": "outlet 3"}, "outlet_still_on"),
    (_raise(OutcomeUnknown("off was sent")), "command outcome unknown: off was sent"),
    (_raise(RuntimeError("private")), "cleanup_exception"),
])
def test_ctrl_c_does_not_hide_that_the_teardown_failed(tmp_path, caplog, teardown, why):
    with pytest.raises(KeyboardInterrupt):
        run(make_plugin(tmp_path, execute_step=_raise(KeyboardInterrupt()), teardown=teardown), tmp_path)
    assert caplog.messages == [f"teardown of case A failed: {why}"]


def test_run_pipeline_gives_a_step_the_default_time_limit(tmp_path):
    seen: list[float] = []
    plugin = make_plugin(tmp_path, execute_step=lambda _c, step, *_: seen.append(step["timeout"]) or {"success": True})
    assert plugin.run_pipeline(case("A"), None)["verdict"] is True
    assert seen == [165.0]


def _give_up(c: Any, *_args: Any, **options: Any) -> bool:
    return fail(c, "FailConfig", "relay stuck", reason_code="relay_stuck", abort_run=True, **options)


@pytest.mark.parametrize("case_id", [101, "101"])
@pytest.mark.parametrize("options", [{}, {"skip_teardown": True}])
def test_a_plugin_that_gives_up_the_bench_ends_the_run(tmp_path, case_id, options):
    plugin = make_plugin(
        tmp_path, [case(case_id), case(102)], verify_env=lambda c, _t: _give_up(c, **options)
    )
    run(plugin, tmp_path)
    record, (row,) = stored(only_run(tmp_path))
    assert (record["status"], record["reason"], record["unfinished_case_ids"]) == ("aborted", "relay_stuck", ["102"])
    assert (row["result_type"], row["comment"], row["attempts_used"]) == ("FailConfig", "relay stuck", 1)
    assert plugin.calls == ["setup_env:101", "verify_env:101", *([] if options else ["teardown:101"])]


@pytest.mark.parametrize("hook", ["verify_env", "execute_step"])
def test_giving_up_the_bench_counts_even_when_the_answer_breaks_the_contract(tmp_path, hook):
    def forgot_to_return(c: Any, *_args: Any) -> None:
        _give_up(c, skip_teardown=True)

    plugin = make_plugin(tmp_path, **{hook: forgot_to_return})
    run(plugin, tmp_path)
    record, (row,) = stored(only_run(tmp_path))
    assert (record["status"], record["reason"], row["result_type"]) == ("aborted", "relay_stuck", "FailConfig")
    assert "teardown:A" not in plugin.calls and "setup_env:B" not in plugin.calls


def test_an_interrupted_step_is_still_cleaned_up(tmp_path):
    plugin = make_plugin(tmp_path, execute_step=_raise(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run(plugin, tmp_path)
    assert plugin.calls == ["setup_env:A", "verify_env:A", "execute_step:A", "teardown:A"]


class _Unreadable(Mapping):
    """A cleanup result that breaks when core reads its keys or its values."""

    def __init__(self, *, keys: bool) -> None:
        self._keys = keys

    def __getitem__(self, _key: str) -> Any:
        raise RuntimeError("private value 42")

    def __iter__(self) -> Any:
        if not self._keys:
            raise RuntimeError("private value 42")
        return iter(("status", "reason_code", "comment"))

    def __len__(self) -> int:
        return 3


FAILED = {"status": "failed", "reason_code": "relay_open", "comment": "relay is open"}


@pytest.mark.parametrize("answer", [
    _Unreadable(keys=False), _Unreadable(keys=True), {**FAILED, "transport_result": "none"},
])
def test_a_cleanup_result_core_cannot_read_ends_the_run(tmp_path, answer):
    run(make_plugin(tmp_path, teardown=answer), tmp_path)
    record, (row,) = stored(only_run(tmp_path))
    assert (record["status"], record["reason"], row["result"]) == ("aborted", "cleanup_result_invalid", "Fail")
    assert "private" not in row["comment"]


def test_the_receipt_of_a_failed_cleanup_is_kept(tmp_path):
    receipt = {"outcome": "ambiguous", "retry_after_s": 1.5}
    run(make_plugin(tmp_path, teardown={**FAILED, "transport_result": receipt}), tmp_path)
    folder = only_run(tmp_path)
    assert stored(folder)[0]["reason"] == "cleanup_outcome_unknown"
    assert _trace(folder)["attempts"][0]["transport_result"] == {**receipt, "status": "unknown"}


# -- agent take-over inside an attempt ----------------------------------------


def _repair(end_reason: str = "done") -> Any:
    return lambda _case, _failure: TakeoverResult(end_reason, {"cli": "x"})


def _first_not_ready(second: Any) -> Any:
    answers = iter([lambda *_: False, second if callable(second) else lambda *_: second])
    return lambda *args: next(answers)(*args)


@pytest.mark.parametrize(("second", "result_type", "comment"), [
    (True, "PassAfterRemediation", ""),
    (False, "FailEnv", "environment still not ready after agent take-over"),
    (None, "FailConfig", "plugin_contract_invalid: verify_env must return True or False, got NoneType"),
    (_raise(RuntimeError("console gone")), "Inconclusive", "exception: console gone"),
    (_raise(OutcomeUnknown("console gone")), "FailEnv", "command outcome unknown: console gone"),
])
def test_only_verify_env_decides_after_an_agent_and_the_case_keeps_its_mark(tmp_path, second, result_type, comment):
    plugin = make_plugin(tmp_path, verify_env=_first_not_ready(second))
    result = _attempt(plugin, _repair())
    assert (result.verdict, result.diagnostic_status, result.comment) == (second is True, result_type, comment)
    assert result.attempts[0]["agent"] == {"cli": "x", "end_reason": "done", "recovered": second is True}
    assert result.failure_snapshot is None or not result.verdict
    assert ("execute_step:A" in plugin.calls) is (second is True)


def test_a_repair_that_did_not_end_with_done_is_not_checked(tmp_path):
    plugin = make_plugin(tmp_path, verify_env=False)
    result = _attempt(plugin, _repair("timeout"))
    assert (result.diagnostic_status, result.comment) == ("FailEnv", "agent take-over ended: timeout")
    assert result.failure_snapshot["reason_code"] == "agent_takeover_failed"
    assert plugin.calls == ["setup_env:A", "verify_env:A", "teardown:A"]


@pytest.mark.parametrize(("policy", "asked_in"), [({}, [3]), ({"failure_policy": "fail"}, [1])])
def test_the_agent_is_asked_only_in_the_last_attempt(tmp_path, policy, asked_in):
    asked = []

    def nobody(c: Any, _failure: Any) -> None:
        asked.append(c["_attempt_index"])

    result = _attempt(make_plugin(tmp_path, verify_env=False), nobody, attempts=3, **policy)
    assert asked == asked_in
    assert result.comment.startswith("env_verify gate failed")
    assert "agent" not in result.attempts[-1]


@pytest.mark.parametrize("answer", [UNKNOWN, _give_up])
def test_the_agent_is_not_asked_when_the_run_has_to_stop(tmp_path, answer):
    assert _attempt(make_plugin(tmp_path, verify_env=answer), _raise(AssertionError("asked"))).abort_run


def test_an_agent_with_an_unknown_outcome_keeps_its_mark(tmp_path):
    error = OutcomeUnknown("a call is still open")
    error.agent = {"cli": "x", "end_reason": "outcome_unknown", "recovered": False}
    result = _attempt(make_plugin(tmp_path, verify_env=False), _raise(error))
    assert (result.abort_reason, result.comment) == (
        "command_outcome_unknown", "command outcome unknown: a call is still open")
    assert result.attempts[0]["agent"] == error.agent


# -- plugin projection of hook payloads ---------------------------------------


@pytest.mark.parametrize("change", [
    lambda p: {**p, "more": {}},
    lambda p: {**p, "data": []},
    lambda p: {**p, "context": {}},
    lambda p: {**p, "context": {**p["context"], "attempt_index": "1"}},
    _raise(RuntimeError("private value 42")),
    None,
])
def test_a_broken_projection_ends_the_run_before_any_hook(tmp_path, change):
    project = change and (lambda _self, _hook, payload: change(payload))
    plugin = make_plugin(tmp_path, project_hook_payload=project)
    run(plugin, tmp_path)
    record, (row,) = stored(only_run(tmp_path))
    assert (record["status"], record["reason"]) == ("aborted", "hook_payload_projection_failed")
    assert (row["result"], row["comment"], plugin.calls) == ("Fail", "hook_payload_projection_failed", [])


@pytest.mark.parametrize(("broken", "hooks", "reason", "commands"), [
    ("pre_step", {}, "hook_payload_projection_failed", []),
    ("post_step", {}, "hook_payload_projection_failed", [""]),
    ("on_failure", {"verify_env": False}, "hook_payload_projection_failed", []),
    ("on_failure", {"execute_step": UNKNOWN}, "command_outcome_unknown", [""]),
    ("on_retry", {"evaluate": False}, "hook_payload_projection_failed", ["x"]),
    ("post_case", {"teardown": FAILED}, "hook_payload_projection_failed", ["x"]),
    ("post_case", {"teardown": {**FAILED, "status": "unknown", "transport_result": UNKNOWN}}, "relay_open", ["x"]),
])
def test_a_projection_that_breaks_later_ends_the_run_too(tmp_path, broken, hooks, reason, commands):
    def project(_self: Any, hook: str, payload: Any) -> Any:
        if hook == broken:
            raise RuntimeError("private value 42")
        return payload

    run(make_plugin(tmp_path, project_hook_payload=project, **hooks), tmp_path)
    folder = only_run(tmp_path)
    record, (row,) = stored(folder)
    assert (record["status"], record["reason"], row["result"]) == ("aborted", reason, "Fail")
    assert _trace(folder)["attempts"][0]["commands"] == commands
    assert not any("private" in path.read_text(encoding="utf-8") for path in folder.rglob("*.json*"))


def _uncopyable(_ctx: Any, data: dict[str, Any]) -> HookResult:
    data["stream"] = (item for item in ())
    return HookResult()


@pytest.mark.parametrize("handler", [_uncopyable, lambda _ctx, _data: HookResult(proceed=1)])  # type: ignore[arg-type]
def test_a_handler_that_breaks_its_contract_ends_the_run(tmp_path, handler):
    dispatcher = HookDispatcher(HookPolicyConfig(enabled_hooks={"pre_case"}))
    dispatcher.register("pre_case", handler)
    result = _attempt(make_plugin(tmp_path), dispatcher=dispatcher)
    assert (result.abort_run, result.abort_reason) == (True, "hook_payload_projection_failed")


def test_a_handler_for_a_hook_that_does_not_exist_is_reported(caplog):
    HookDispatcher().register("on_failrue", _uncopyable)
    assert "unknown hook name: on_failrue" in caplog.text


# -- case ids, commands and limits --------------------------------------------


def test_an_alias_selects_exactly_its_case(tmp_path):
    cases = [case("A", aliases=[" ", "f"]), case("B", aliases="f"), case("C")]
    assert [row["case_id"] for row in run(make_plugin(tmp_path, cases), tmp_path, ["f"])["results"]] == ["A"]


@pytest.mark.parametrize(("command", "lines"), [
    (["  a ", "", 5], ["a", "5"]), (" a ", ["a"]), (None, []),
])
def test_step_command_lines_are_clean_strings(command, lines):
    assert step_command_lines(command) == lines


def test_a_list_of_commands_is_shown_line_by_line(tmp_path):
    steps = [{"id": "s", "command": ["a", "b"]}]
    run(make_plugin(tmp_path, [case("A", steps=steps)]), tmp_path)
    assert _trace(only_run(tmp_path))["attempts"][0]["commands"] == ["a\nb"]


def test_the_limits_of_the_plugin_reach_the_attempt(tmp_path):
    (tmp_path / "agent-config.yaml").write_text("execution: {retry: {max_attempts: 3}, timeout: {max_seconds: 7}}\n")
    run(make_plugin(tmp_path, [case("A")], evaluate=False), tmp_path)
    attempts = _trace(only_run(tmp_path))["attempts"]
    assert [attempt["timeout_seconds"] for attempt in attempts] == [7.0, 7.0, 7.0]
