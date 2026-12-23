"""What a runner can do with RunContext, and what is on disk afterwards."""

from __future__ import annotations

import json
import shutil
from contextlib import suppress
from decimal import Decimal
from pathlib import Path

import pytest

from testpilot.api import fail
from testpilot.core.results import PluginContractError
from tests.demo import case, make_plugin, only_run, run, stored

LONE_SURROGATE = b"\xff boot".decode("utf-8", "surrogateescape")


def stored_run(root):
    return json.loads((only_run(root) / "run.json").read_text(encoding="utf-8"))


def run_all(context):
    for selected in context.cases:
        context.run_case(selected)


def swallow(context):
    """A runner that ignores every error, also the abort."""
    for selected in context.cases:
        with suppress(Exception):
            context.run_case(selected)


def dead_bench(runtime_case, *_):
    return fail(runtime_case, "FailEnv", "no answer", reason_code="bench_dead", abort_run=True)


@pytest.mark.parametrize("repeat", [None, 2])
def test_a_kept_fail_cannot_be_turned_into_a_pass(tmp_path, repeat):
    def flip(context):
        for selected in context.cases:
            kept = context.run_case(selected)
            kept.retry.verdict, kept.retry.diagnostic_status = True, "Pass"

    result = run(make_plugin(tmp_path, [case("A")], runner=flip, evaluate=False), tmp_path, repeat=repeat)
    assert result["overall"] == "FAIL"
    assert {row["result"] for row in result["results"]} == {"Fail"}


BLOCKED = pytest.mark.parametrize("block", [
    lambda run_folder: (run_folder / "results.jsonl").mkdir(),
    lambda run_folder: (run_folder / "agent_trace").touch(),
], ids=["results.jsonl", "agent_trace"])


@BLOCKED
def test_a_result_counts_only_when_it_is_on_disk(tmp_path, block):
    def runner(context):
        block(context.artifact_dir)
        swallow(context)

    result = run(make_plugin(tmp_path, [case("A")], runner=runner), tmp_path)
    assert (result["overall"], result["unfinished_case_ids"]) == ("FAIL", ["A"])


@BLOCKED
def test_an_abort_counts_also_when_the_result_cannot_be_written(tmp_path, block):
    def runner(context):
        block(context.artifact_dir)
        swallow(context)

    plugin = make_plugin(tmp_path, runner=runner, verify_env=dead_bench)
    result = run(plugin, tmp_path)
    assert (result["status"], result["reason"]) == ("aborted", "bench_dead")
    assert not [call for call in plugin.calls if call.endswith(":B")]
    assert (only_run(tmp_path) / "run-abort.json").is_file()


def test_record_keeps_any_number_and_any_comment(tmp_path):
    def runner(context):
        context.record("A", passed=True, duration_seconds=Decimal("1.5"), comment=Path("logs/a.txt"))

    result = run(make_plugin(tmp_path, [case("A")], runner=runner), tmp_path, repeat=2)
    assert result["overall"] == "PASS"
    assert [(row["duration_seconds"], row["comment"]) for row in result["results"]] == [(1.5, "logs/a.txt")] * 2


def test_a_recorded_result_says_who_made_it(tmp_path):
    def runner(context):
        context.record("A", passed=False, duration_seconds=2, comment="measured outside")
        context.record("B", passed=True)
        context.record("C", passed=False, result_type="FailEnv")

    run(make_plugin(tmp_path, [case("A"), case("B"), case("C")], runner=runner), tmp_path)
    folder = only_run(tmp_path)
    first, second, third = stored(folder)[1]
    assert first == {
        "case_id": "A", "round": 1, "result": "Fail", "result_type": "FailTest", "duration_seconds": 2.0,
        "attempts_used": 1, "comment": "measured outside", "source": "plugin_runner", "agent": "",
    }
    assert (second["result"], second["result_type"]) == ("Pass", "")
    assert (third["result"], third["result_type"]) == ("Fail", "FailEnv")
    traces = [json.loads((folder / "agent_trace" / f"{name}.json").read_text(encoding="utf-8")) for name in "AB"]
    assert [(trace["attempts"], trace["final"]) for trace in traces] == [
        ([{"attempt": 1, "verdict": False, "comment": "measured outside"}], {"status": "Fail", "comment": "measured outside"}),
        ([{"attempt": 1, "verdict": True, "comment": ""}], {"status": "Pass", "comment": ""}),
    ]


def test_a_case_id_may_be_a_number(tmp_path):
    def runner(context):
        context.run_case(context.cases[0])
        context.record(context.cases[1]["id"], passed=True)

    result = run(make_plugin(tmp_path, [case(101), case(102)], runner=runner), tmp_path)
    assert (result["overall"], [row["case_id"] for row in result["results"]]) == ("PASS", ["101", "102"])


@pytest.mark.parametrize(("misuse", "text"), [
    (lambda c: c.record("A", passed="no"), "record passed must return True or False, got str"),
    (lambda c: c.record("A", passed=True, result_type="FailEnv"), "record takes a result_type only for a failure"),
    (lambda c: c.record("A", passed=False, result_type="Banana"),
     "record result_type must be one of FailTest, FailEnv, FailConfig, Inconclusive, got 'Banana'"),
    (lambda c: c.record("C", passed=True), "case 'C' is not selected in this run"),
    (lambda c: (c.record("A", passed=False), c.record("A", passed=True)), "case 'A' already has a result in this round"),
    (lambda c: c.run_case({"id": "A"}), "case 'A' is not the selected one; run_case takes it unchanged"),
    (lambda c: c.run_case({**c.cases[0], "port": 7}), "case 'A' is not the selected one; run_case takes it unchanged"),
    (lambda c: fail(c.cases[0], "Banana", "x"),
     "fail result_type must be one of FailTest, FailEnv, FailConfig, Inconclusive, got 'Banana'"),
    (lambda c: fail(c.cases[0], "FailEnv", "x", skip_teardown=True),
     "fail skip_teardown needs abort_run=True: no case may start on a bench left as it is"),
])
def test_misuse_in_a_runner_is_an_error_that_says_why(tmp_path, misuse, text):
    with pytest.raises(PluginContractError) as caught:
        run(make_plugin(tmp_path, [case("A")], runner=misuse), tmp_path)
    assert str(caught.value) == text
    assert stored_run(tmp_path)["reason"] == text


def test_a_case_changed_in_place_is_refused(tmp_path):
    def runner(context):
        context.cases[0]["steps"].clear()
        context.run_case(context.cases[0])

    with pytest.raises(PluginContractError, match="case 'A' is not the selected one"):
        run(make_plugin(tmp_path, runner=runner, execute_step={"success": False}), tmp_path)
    assert stored_run(tmp_path)["overall"] == "FAIL"


def test_a_case_may_hold_an_object_that_equals_only_itself(tmp_path):
    assert run(make_plugin(tmp_path, [case("A", probe=object())], runner=run_all), tmp_path)["overall"] == "PASS"


@pytest.mark.parametrize("runner", [None, run_all, swallow])
def test_no_case_starts_after_an_abort(tmp_path, runner):
    plugin = make_plugin(tmp_path, runner=runner, setup_env=dead_bench)
    result = run(plugin, tmp_path)
    assert plugin.calls == ["setup_env:A", "teardown:A"]
    assert (result["status"], result["overall"], result["reason"]) == ("aborted", "FAIL", "bench_dead")
    assert json.loads((only_run(tmp_path) / "run-abort.json").read_text(encoding="utf-8")) == {
        "case_id": "A", "reason": "bench_dead", "executed_case_count": 1, "requested_case_count": 2,
        "unexecuted_case_ids": ["B"],
    }


def test_a_stopped_run_is_no_pass_even_without_a_reason(tmp_path):
    def runner(context):
        context.record("A", passed=True)
        context.stop("")

    result = run(make_plugin(tmp_path, [case("A")], runner=runner), tmp_path)
    assert (result["status"], result["overall"]) == ("aborted", "FAIL")


def itself(runtime_case, *_):
    fail(runtime_case, "FailTest", "limit missing")
    runtime_case["_last_failure"]["metadata"] = {"case": runtime_case}
    return False


@pytest.mark.parametrize(("hooks", "result"), [
    ({"execute_step": {"success": True, "output": LONE_SURROGATE}}, "Pass"),
    ({"evaluate": lambda c, *_: fail(c, "FailTest", LONE_SURROGATE)}, "Fail"),
    ({"evaluate": itself}, "Fail"),
    ({"runner": lambda c: [c.record(x["id"], passed=True, comment=LONE_SURROGATE) for x in c.cases]}, "Pass"),
], ids=["output", "comment", "a value that contains itself", "record"])
def test_a_value_no_file_can_hold_costs_no_case(tmp_path, hooks, result):
    assert run(make_plugin(tmp_path, **hooks), tmp_path)["status"] == "ok"
    folder = only_run(tmp_path)
    assert [row["result"] for row in stored(folder)[1]] == [result, result]
    assert sorted(path.name for path in (folder / "agent_trace").iterdir()) == ["A.json", "B.json"]


def test_a_value_json_does_not_know_is_kept_as_text(tmp_path):
    def evaluate(runtime_case, *_):
        fail(runtime_case, "FailTest", "limit missing")
        runtime_case["_last_failure"]["metadata"] = {"log": Path("logs/a.txt"), "link": object()}
        return False

    run(make_plugin(tmp_path, [case("A")], evaluate=evaluate), tmp_path)
    trace = json.loads((only_run(tmp_path) / "agent_trace" / "A.json").read_text(encoding="utf-8"))
    assert trace["failure_snapshot"]["metadata"] == {"log": "logs/a.txt", "link": "<object>"}


@pytest.mark.parametrize("gone", [lambda own: own, lambda own: own.parent])
def test_a_plugin_may_remove_its_own_folder(tmp_path, gone):
    plugin = make_plugin(tmp_path, teardown=lambda c, *_: shutil.rmtree(gone(Path(c["_artifact_dir"]))))
    result = run(plugin, tmp_path)
    assert (result["overall"], len(stored(only_run(tmp_path))[1])) == ("PASS", 2)


def test_ctrl_c_stays_ctrl_c_when_the_own_folder_is_gone(tmp_path):
    def step(runtime_case, *_):
        shutil.rmtree(runtime_case["_artifact_dir"])
        raise KeyboardInterrupt

    plugin = make_plugin(tmp_path, runner=swallow, execute_step=step)
    with pytest.raises(KeyboardInterrupt):
        run(plugin, tmp_path)
    assert not [call for call in plugin.calls if call.endswith(":B")]
    assert stored_run(tmp_path)["status"] == "interrupted"


def test_only_a_used_folder_of_a_case_is_kept(tmp_path):
    def setup(runtime_case, *_):
        if runtime_case["id"] == "A":
            (Path(runtime_case["_artifact_dir"]) / "log.txt").write_text("x", encoding="utf-8")
        return True

    run(make_plugin(tmp_path, setup_env=setup), tmp_path)
    kept = [path.relative_to(only_run(tmp_path)).as_posix() for path in only_run(tmp_path).glob("artifacts/**/*")]
    assert sorted(kept) == ["artifacts/A", "artifacts/A/log.txt"]
