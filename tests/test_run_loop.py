"""One round from the outside: status, files on disk, order of the hooks, and what the caller gets."""

from __future__ import annotations

import asyncio
import json
import re
import signal
from datetime import date
from types import SimpleNamespace

import pytest

from testpilot.api import OutcomeUnknown, PreparedRun, TakeoverRequest, fail
from testpilot.core import provenance, run_loop
from testpilot.core.orchestrator import Orchestrator
from testpilot.core.results import CaseSelectionError, PluginContractError
from testpilot.schema.case_schema import CaseValidationError
from testpilot.takeover.session import TakeoverResult
from tests.demo import case, make_plugin, only_run, run, stored

SECRET = "hunter2"


def raises(error):
    def hook(*_args, **_kwargs):
        raise error

    return hook


def record_of(root):
    return json.loads((only_run(root) / "run.json").read_text(encoding="utf-8"))


def orchestrator_of(plugin, root):
    orchestrator = Orchestrator(project_root=root)
    orchestrator.loader = SimpleNamespace(load=lambda _name: plugin)
    return orchestrator


# --- the verdict


@pytest.mark.parametrize("passed", [True, False])
def test_trace_row_and_report_copy_the_verdict(tmp_path, passed):
    result = run(make_plugin(tmp_path, [case("A")], evaluate=passed), tmp_path)
    word, overall = ("Pass", "PASS") if passed else ("Fail", "FAIL")
    folder = only_run(tmp_path)
    record, (row,) = stored(folder)
    trace = json.loads((folder / "agent_trace" / "A.json").read_text(encoding="utf-8"))
    assert (trace["final"]["status"], trace["final"]["evaluation_verdict"]) == (word, word)
    assert {attempt["status"] for attempt in trace["attempts"]} == {word}
    assert (row["result"], result["results"]) == (word, [row])
    assert (record["overall"], result["overall"]) == (overall, overall)
    report = (folder / "report.md").read_text(encoding="utf-8")
    assert f"- Overall: {overall}" in report and f"| 1 | {word} |" in report


@pytest.mark.parametrize("passed", [True, False])
def test_band_key_in_a_case_never_changes_the_result(tmp_path, passed):
    cases = [case("A", bands=["5g"]), case("B", bands=[], band="none", results={"5g": "Fail", "6g": "Pass"}), case("C")]
    run(make_plugin(tmp_path, cases, evaluate=passed), tmp_path)
    record, rows = stored(only_run(tmp_path))
    assert [row["result"] for row in rows] == ["Pass" if passed else "Fail"] * 3
    assert record["overall"] == ("PASS" if passed else "FAIL")


@pytest.mark.parametrize(("cases", "runner", "reason"), [
    (None, lambda context: {"overall": "PASS", "status": "ok"}, "the runner recorded no result for some selected cases"),
    (None, lambda context: context.record("A", passed=True), "the runner recorded no result for some selected cases"),
    ([], lambda context: None, "no case was selected"),
    ([], None, "no case was selected"),
], ids=["runner records nothing", "runner leaves one out", "runner without a case", "no case"])
def test_a_round_without_a_result_is_never_a_pass(tmp_path, cases, runner, reason):
    result = run(make_plugin(tmp_path, cases, runner=runner), tmp_path)
    assert (result["overall"], result["reason"]) == ("FAIL", reason)
    assert record_of(tmp_path)["round_counts"] == {"Incomplete": 1}


def test_a_run_without_hardware_executes_traces_and_reports_every_case(tmp_path):
    plugin = make_plugin(tmp_path)
    assert run(plugin, tmp_path)["overall"] == "PASS"
    hooks = ("setup_env", "verify_env", "execute_step", "evaluate", "teardown")
    assert plugin.calls == [f"{hook}:{case_id}" for case_id in "AB" for hook in hooks]
    folder = only_run(tmp_path)
    assert [path.name for path in sorted((folder / "agent_trace").iterdir())] == ["A.json", "B.json"]
    report = (folder / "report.md").read_text(encoding="utf-8")
    assert "| A | 0.0 s | 1 | Pass | — |\n| B | 0.0 s | 1 | Pass | — |" in re.sub(r"\d+\.\d s", "0.0 s", report)


# --- selection


@pytest.mark.parametrize(("asked", "ran"), [(None, ["A", "B"]), (["B"], ["B"]), (["second", "A"], ["A", "B"])])
def test_every_selected_case_runs_also_when_selected_by_an_alias(tmp_path, asked, ran):
    plugin = make_plugin(tmp_path, [case("A"), case("B", aliases=["second"])])
    assert [row["case_id"] for row in run(plugin, tmp_path, asked)["results"]] == ran


@pytest.mark.parametrize("ids", [
    ["A", ""], ["A", ".."], ["A", "."], ["A", "x" * 246], ["a b", "a_b"], ["A", "A"],
])
def test_an_id_that_cannot_name_its_files_is_refused_before_any_case_runs(tmp_path, ids):
    plugin = make_plugin(tmp_path, [case(case_id) for case_id in ids])
    with pytest.raises(PluginContractError) as caught:
        run(plugin, tmp_path)
    assert plugin.calls == []
    assert record_of(tmp_path)["reason"] == str(caught.value) != ""


def test_the_longest_id_that_is_accepted_can_be_written(tmp_path):
    assert run(make_plugin(tmp_path, [case("x" * 245)]), tmp_path)["overall"] == "PASS"


@pytest.mark.parametrize("ids", [["D1", "D1"], ["a b", "a_b"], ["", "x"]])
def test_ids_are_checked_as_validate_case_leaves_them(tmp_path, ids):
    new = iter(ids)
    plugin = make_plugin(tmp_path, validate_case=lambda _self, selected: selected.update(id=next(new)))
    with pytest.raises(PluginContractError):
        run(plugin, tmp_path)
    assert plugin.calls == []


def test_a_case_the_plugin_refuses_never_runs(tmp_path):
    def validate(_self, selected):
        if selected["id"] == "B":
            raise CaseValidationError("no limit")

    plugin = make_plugin(tmp_path, validate_case=validate)
    with pytest.raises(CaseValidationError):
        run(plugin, tmp_path)
    assert plugin.calls == []


@pytest.mark.parametrize("given", [{True: 1, "name": 2}, {date(2026, 1, 1): "up"}])
def test_any_key_yaml_can_write_is_fine_in_a_case(tmp_path, given):
    assert run(make_plugin(tmp_path, [case("A", expected=given)]), tmp_path)["overall"] == "PASS"


def test_prepare_run_may_give_a_generator(tmp_path):
    plugin = make_plugin(tmp_path, prepare_run=lambda _self, _ids: PreparedRun(cases=(case(i) for i in "AB")))
    result = run(plugin, tmp_path)
    assert (result["overall"], result["cases_count"]) == ("PASS", 2)


# --- a run that does not get far still leaves a record


def test_run_json_says_running_before_the_plugin_is_asked_anything(tmp_path):
    seen = []

    def prepare(_self, _ids):
        seen.append(record_of(tmp_path)["status"])
        return PreparedRun(cases=[case("A")])

    run(make_plugin(tmp_path, prepare_run=prepare), tmp_path)
    assert seen == ["running"]


@pytest.mark.parametrize("hook", [
    "bind_project_root", "create_runner", "create_reporter", "prepare_run", "discover_cases", "validate_case",
    "execution_policy",
])
def test_a_hook_that_raises_leaves_a_final_record_without_its_text(tmp_path, hook):
    plugin = make_plugin(tmp_path, **{hook: raises(OSError(SECRET))})
    with pytest.raises(OSError, match=SECRET) as caught:
        run(plugin, tmp_path)
    record = record_of(tmp_path)
    assert (record["status"], record["overall"], record["reason"]) == ("error", "FAIL", "OSError")
    assert record["finished_at"] and record["provenance"]["plugin"]["sha256"] and "path" in record["testbed"]
    assert caught.value.run_payload["artifact_dir"] == str(only_run(tmp_path))
    assert plugin.calls == []
    assert not [path for path in only_run(tmp_path).rglob("*") if path.is_file() and SECRET in path.read_text(encoding="utf-8")]


def test_artifacts_that_are_no_mapping_stop_the_run_before_any_case(tmp_path):
    plugin = make_plugin(tmp_path, prepare_run=lambda _self, _ids: PreparedRun(cases=[case("A")], artifacts=None))
    with pytest.raises(TypeError):
        run(plugin, tmp_path)
    assert (record_of(tmp_path)["status"], plugin.calls) == ("error", [])


def test_a_refused_testbed_is_recorded_and_its_text_is_not(tmp_path, caplog):
    plugin = make_plugin(tmp_path, bind_testbed_config=raises(ValueError(SECRET)))
    result = run(plugin, tmp_path, ["A", "B"])
    assert (result["status"], result["reason"], plugin.calls) == ("aborted", "testbed_config_binding_failed", [])
    assert (result["run_abort"]["requested_case_count"], result["run_abort"]["unexecuted_case_ids"]) == (2, ["A", "B"])
    record = record_of(tmp_path)
    assert record["provenance"]["plugin"]["sha256"] and "path" in record["testbed"]
    assert "refused the testbed" in caplog.text and SECRET not in caplog.text


def test_an_interrupt_while_the_source_is_read_leaves_a_final_record(tmp_path):
    orchestrator = orchestrator_of(make_plugin(tmp_path), tmp_path)
    orchestrator.loader.distribution_of = raises(KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        orchestrator.run("demo")
    assert record_of(tmp_path)["status"] == "interrupted"


def test_a_file_that_cannot_be_read_at_the_end_costs_no_result(tmp_path, monkeypatch):
    monkeypatch.setattr(provenance, "changed_files", raises(PermissionError))
    assert run(make_plugin(tmp_path), tmp_path)["overall"] == "PASS"
    record = record_of(tmp_path)
    assert (record["status"], record["provenance"]["plugin"]["error"]) == ("ok", "PermissionError")


def test_a_dangling_reports_link_is_an_error_and_not_an_endless_loop(tmp_path):
    (tmp_path / "plugins" / "demo").mkdir(parents=True)
    (tmp_path / "plugins" / "demo" / "reports").symlink_to(tmp_path / "unmounted" / "share")
    before = signal.signal(signal.SIGALRM, raises(TimeoutError("still looking for a free run id")))
    signal.setitimer(signal.ITIMER_REAL, 2)
    try:
        with pytest.raises(FileExistsError):
            run(make_plugin(tmp_path), tmp_path)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def test_two_runs_of_the_same_moment_get_two_folders(tmp_path, monkeypatch):
    moments = iter([run_loop.datetime(2026, 1, 1), run_loop.datetime(2026, 1, 1), run_loop.datetime(2026, 1, 2)])
    monkeypatch.setattr(run_loop, "datetime", SimpleNamespace(now=lambda: next(moments)))
    orchestrator = SimpleNamespace(plugins_dir=tmp_path)
    names = [run_loop._new_run_directory(orchestrator, "demo")[0] for _ in range(2)]
    assert names == ["20260101T000000000000", "20260102T000000000000"]


# --- interrupts, unknown outcomes, errors


@pytest.mark.parametrize("error", [KeyboardInterrupt, asyncio.CancelledError, pytest.fail.Exception, SystemExit(2)])
def test_whatever_is_no_ordinary_error_ends_the_run_as_interrupted(tmp_path, error):
    plugin = make_plugin(tmp_path, evaluate=raises(error))
    with pytest.raises(BaseException) as caught:
        run(plugin, tmp_path)
    assert not isinstance(caught.value, Exception)
    assert caught.value.run_payload["status"] == "interrupted"
    record = record_of(tmp_path)
    assert (record["status"], record["overall"], record["unfinished_case_ids"]) == ("interrupted", "FAIL", ["A", "B"])
    assert "- Not run: A, B" in (only_run(tmp_path) / "report.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(("given", "code"), [(0, 130), (None, 130), (2, 2), ("no link", "no link")])
def test_a_hook_that_exits_never_ends_the_callers_script_with_success(tmp_path, given, code):
    with pytest.raises(SystemExit) as caught:
        run(make_plugin(tmp_path, evaluate=raises(SystemExit(given))), tmp_path)
    assert caught.value.code == code


def test_an_unknown_outcome_in_a_runner_aborts(tmp_path):
    def runner(context):
        context.record("A", passed=True)
        raise OutcomeUnknown("reset was sent")

    result = run(make_plugin(tmp_path, runner=runner), tmp_path)
    assert (result["status"], result["reason"]) == ("aborted", "command_outcome_unknown")
    assert (result["overall"], result["unfinished_case_ids"]) == ("FAIL", ["B"])


@pytest.mark.parametrize(("asked", "count", "left"), [(None, 2, ["B"]), (["A"], 1, [])])
def test_run_abort_json_names_the_cases_a_runner_left_out(tmp_path, asked, count, left):
    def runner(context):
        context.run_case(context.cases[0])
        raise OutcomeUnknown("reset was sent")

    run(make_plugin(tmp_path, runner=runner), tmp_path, asked)
    abort = json.loads((only_run(tmp_path) / "run-abort.json").read_text(encoding="utf-8"))
    assert (abort["executed_case_count"], abort["requested_case_count"]) == (1, count)
    assert abort["unexecuted_case_ids"] == left


# --- the policy of the plugin


@pytest.mark.parametrize("source", ["plugin", "agent-config.yaml"])
def test_the_record_says_sequential_whatever_was_asked_for(tmp_path, caplog, source):
    wanted = {"mode": "parallel", "max_concurrency": 4}
    if source == "plugin":
        plugin = make_plugin(tmp_path, execution_policy=lambda _self, _case: wanted)
    else:
        (tmp_path / source).write_text(json.dumps({"execution": wanted}), encoding="utf-8")
        plugin = make_plugin(tmp_path)
    run(plugin, tmp_path)
    execution = record_of(tmp_path)["execution"]
    trace = json.loads((only_run(tmp_path) / "agent_trace" / "A.json").read_text(encoding="utf-8"))
    assert (execution["mode"], execution["max_concurrency"]) == ("sequential", 1)
    assert trace["execution"] == execution
    assert "execution mode=parallel is not supported" in caplog.text


@pytest.mark.parametrize(("config", "attempts", "seconds"), [
    ("", 2, 165), ("execution: {retry: {max_attempts: 3}, timeout: {max_seconds: 7}}", 3, 7),
    ("execution: {retry: 5, timeout: [7]}", 2, 165), ("execution: fast\nremediation: {tier2: yes}", 2, 165),
    ("remediation: yes", 2, 165),
])
def test_agent_config_reaches_the_attempt(tmp_path, config, attempts, seconds):
    (tmp_path / "agent-config.yaml").write_text(config, encoding="utf-8")
    run(make_plugin(tmp_path, [case("A")], evaluate=False), tmp_path)
    trace = json.loads((only_run(tmp_path) / "agent_trace" / "A.json").read_text(encoding="utf-8"))
    assert (trace["final"]["attempts_used"], trace["attempts"][0]["timeout_seconds"]) == (attempts, seconds)


@pytest.mark.parametrize(("content", "text"), [
    (b"execution: [", "agent-config.yaml cannot be read: ParserError"),
    (b"name: \xff", "agent-config.yaml cannot be read: UnicodeDecodeError"),
    (b"- execution", "agent-config.yaml must be a mapping, got list"),
])
def test_a_broken_agent_config_stops_the_run(tmp_path, content, text):
    (tmp_path / "agent-config.yaml").write_bytes(content)
    plugin = make_plugin(tmp_path)
    with pytest.raises(PluginContractError, match=text):
        run(plugin, tmp_path)
    assert plugin.calls == []


# --- reports never cost a result


class Reporter:
    def build_reports(self, result):
        (result.artifact_dir / "report.csv").write_text("A,Pass\n", encoding="utf-8")
        return "report.csv"


def second_time(error):
    """create_reporter is called once before the run and once after it."""
    calls = []

    def create(_self):
        calls.append(1)
        if len(calls) > 1:
            raise error

    return create


def template(folder, text, suffix=".md"):
    path = folder / f"own{suffix}"
    path.write_text(text, encoding="utf-8")
    return lambda _self: path


@pytest.mark.parametrize(("hooks", "problem"), [
    ({"report_template": raises(FileNotFoundError(SECRET))}, "report_template: FileNotFoundError"),
    ({"report_template": lambda _self: 5}, "report_template: TypeError"),
    ({"create_reporter": second_time(ValueError(SECRET))}, "plugin reporter failed: ValueError"),
    ({"create_reporter": lambda _self: SimpleNamespace(build_reports=raises(ValueError(SECRET)))},
     "plugin reporter failed: ValueError"),
])
def test_a_broken_report_hook_costs_only_its_report(tmp_path, hooks, problem):
    result = run(make_plugin(tmp_path, **hooks), tmp_path)
    record = record_of(tmp_path)
    assert (result["overall"], record["overall"], record["status"]) == ("PASS", "PASS", "ok")
    assert (result["report_error"], record["report_error"], record["report"]) == (problem, problem, "report.md")
    assert problem in (only_run(tmp_path) / "report.md").read_text(encoding="utf-8")


def test_a_report_field_no_file_can_hold_costs_no_report(tmp_path):
    plugin = make_plugin(
        tmp_path, report_template=template(tmp_path, "{{status}} {{plugin.fw}}", ".html"),
        report_fields=lambda _self, _row: {"fw": "\udcff"},
    )
    assert run(plugin, tmp_path)["overall"] == "PASS"
    assert (only_run(tmp_path) / "report.html").read_text(encoding="utf-8") == "ok \\udcff"


def test_ctrl_c_stays_ctrl_c_when_a_report_hook_fails(tmp_path):
    plugin = make_plugin(tmp_path, evaluate=raises(KeyboardInterrupt), report_template=raises(FileNotFoundError))
    with pytest.raises(KeyboardInterrupt):
        run(plugin, tmp_path)
    assert record_of(tmp_path)["status"] == "interrupted"


@pytest.mark.parametrize("hooks", [
    {"report_template": raises(KeyboardInterrupt)},
    {"create_reporter": lambda _self: SimpleNamespace(build_reports=raises(KeyboardInterrupt))},
])
def test_ctrl_c_while_a_report_is_written_keeps_the_finished_result(tmp_path, hooks):
    with pytest.raises(KeyboardInterrupt):
        run(make_plugin(tmp_path, **hooks), tmp_path)
    record = record_of(tmp_path)
    assert (record["status"], record["overall"], record["round_counts"]) == ("ok", "PASS", {"Pass": 1})
    assert record["finished_at"]


def test_a_plugin_reporter_replaces_the_core_report(tmp_path):
    result = run(make_plugin(tmp_path, create_reporter=lambda _self: Reporter()), tmp_path)
    folder = only_run(tmp_path)
    assert result["plugin_report"] == "report.csv" and "report" not in record_of(tmp_path)
    assert (folder / "report.csv").is_file() and not (folder / "report.md").exists()


@pytest.mark.parametrize(("hooks", "why"), [
    ({"runner": lambda context: context.stop("bench_not_ready")}, "bench_not_ready"),
    ({"runner": lambda context: None}, "the runner recorded no result for some selected cases"),
    ({"cases": []}, "no case was selected"),
])
def test_core_writes_the_report_of_a_run_without_a_result(tmp_path, hooks, why):
    run(make_plugin(tmp_path, create_reporter=lambda _self: Reporter(), **hooks), tmp_path)
    folder = only_run(tmp_path)
    assert f"- Reason: {why}\n" in (folder / "report.md").read_text(encoding="utf-8")
    assert not (folder / "report.csv").exists()


def test_a_plugin_reporter_is_told_how_the_round_ended(tmp_path):
    told = []
    plugin = make_plugin(
        tmp_path, create_reporter=lambda _self: SimpleNamespace(build_reports=told.append), version="1.2.3",
        prepare_run=lambda self, _ids: PreparedRun(cases=self.discover_cases(), artifacts={"bench": "b1"}),
        setup_env=lambda c, _topology: not told or fail(c, "FailEnv", "no bench", abort_run=True),
    )
    run(plugin, tmp_path, repeat=2)
    assert [(each.round, each.status, each.cases_count, len(each.cases)) for each in told] == [(1, "ok", 2, 2), (2, "aborted", 2, 1)]
    assert (told[1].plugin_version, told[1].artifacts["bench"]) == ("1.2.3", "b1")


def test_core_writes_the_report_of_a_run_that_broke_off(tmp_path):
    plugin = make_plugin(tmp_path, create_reporter=lambda _self: Reporter(), evaluate=raises(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        run(plugin, tmp_path)
    folder = only_run(tmp_path)
    assert record_of(tmp_path)["report"] == "report.md" and not (folder / "report.csv").exists()
    assert "- Status: interrupted" in (folder / "report.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("runner", [lambda context: context.stop("bench_not_ready"), lambda context: None])
def test_core_writes_the_report_of_a_run_without_any_result(tmp_path, runner):
    """The migration guide tells a plugin to stop so when the bench is not ready."""
    result = run(make_plugin(tmp_path, runner=runner, create_reporter=lambda _self: Reporter()), tmp_path)
    folder = only_run(tmp_path)
    assert result["overall"] == "FAIL" and "- Not run: A, B" in (folder / "report.md").read_text(encoding="utf-8")
    assert not (folder / "report.csv").exists()


# --- several runs on one orchestrator, and the agents


def test_a_run_keeps_nothing_of_the_run_before(tmp_path):
    orchestrator = orchestrator_of(make_plugin(tmp_path), tmp_path)
    orchestrator.run("demo", ["A"])
    result = orchestrator.run("demo", ["B"])
    assert [row["case_id"] for row in result["results"]] == ["B"]
    assert list(orchestrator.agent_recovery_support) == ["B"]


def test_a_run_that_fails_in_preparation_leaves_nothing_for_the_next_one(tmp_path):
    orchestrator = orchestrator_of(make_plugin(tmp_path), tmp_path)
    with pytest.raises(CaseSelectionError, match="no such case: nope"):
        orchestrator.run("demo", ["nope"])
    result = orchestrator.run("demo", ["A"])
    assert (result["overall"], result["reason"], result["unfinished_case_ids"]) == ("PASS", "", [])
    assert list(orchestrator.agent_recovery_support) == ["A"]


def test_the_orchestrator_lists_plugins_and_their_cases(tmp_path):
    orchestrator = orchestrator_of(make_plugin(tmp_path), tmp_path)
    orchestrator.loader.discover = lambda: ["demo"]
    assert orchestrator.discover_plugins() == ["demo"]
    assert [listed["id"] for listed in orchestrator.list_cases("demo")] == ["A", "B"]


def with_agent(tmp_path, adapter, timeout="5"):
    """An orchestrator whose environment never gets ready, so that tier 2 asks *adapter* once per case."""
    (tmp_path / "agent-config.yaml").write_text(
        "hooks: {enabled_hooks: [on_failure, on_retry]}\n"
        "remediation: {enabled: true, tier2: {enabled: true, escalate_after_tier1_failures: 1, "
        f"timeout_seconds: {timeout}}}}}\n", encoding="utf-8",
    )
    plugin = make_plugin(
        tmp_path, verify_env=False,
        build_tier2_remediation_context=lambda _self, *_args, **_kwargs: {
            "diagnosis": "link is down", "verify_env_definition": "link is up",
            "capabilities": [{"executor_key": "power", "description": "power cycle", "execution_boundary": "stand",
                              "params_schema": {}}],
        },
        execute_tier2_remediation=lambda _self, *_args: {"success": False},
    )
    orchestrator = orchestrator_of(plugin, tmp_path)
    orchestrator.agent_adapter = adapter
    return orchestrator


def test_an_agent_that_cannot_be_reached_is_not_asked_again_before_the_next_run(tmp_path):
    asked = []

    def adapter(_prompt, *, timeout_seconds):
        asked.append(timeout_seconds)
        if len(asked) == 1:
            raise ConnectionError(SECRET)

    orchestrator = with_agent(tmp_path, adapter)
    result = orchestrator.run("demo")
    assert asked == [5.0]
    assert result["agent_session_degraded"] == {"degraded": True, "reason": "ConnectionError"}
    assert [entry["error"] for entry in result["tier2_remediation"]["audit"]] == [
        "tier-2 request/plan failed (AgentProviderCallError)", "tier-2 request/plan failed (AgentCallSkipped)",
    ]
    assert SECRET not in json.dumps(result)
    assert orchestrator.run("demo")["agent_session_degraded"] == {"degraded": False, "reason": ""}
    assert asked == [5.0] * 3


@pytest.mark.parametrize(("given", "used", "warning"), [
    ("600", 600.0, []), ("601", 600.0, ["tier2.timeout_seconds exceeded one-shot limit; clamped to 600.0"]),
    *((bad, 60.0, ["tier2.timeout_seconds invalid; using default 60.0"]) for bad in ("0", "-1", "soon", ".inf", ".nan")),
])
def test_the_time_limit_of_an_agent_call_is_always_a_sane_number(tmp_path, given, used, warning):
    asked = []
    result = with_agent(tmp_path, lambda _prompt, *, timeout_seconds: asked.append(timeout_seconds), given).run("demo")
    assert asked == [used, used]
    assert {tuple(entry["warnings"]) for entry in result["tier2_remediation"]["audit"]} == {tuple(warning)}


def test_a_take_over_is_a_call_in_the_cost_report_of_its_round(tmp_path, monkeypatch):
    ready = []

    def session(_request, agent, _audit_file):
        ready.append(True)
        return TakeoverResult("done", {"cli": agent.cli, "end_reason": "done"})

    monkeypatch.setattr("testpilot.takeover.run_session", session)
    monkeypatch.setattr("testpilot.core.orchestrator.enabled_agent", lambda: SimpleNamespace(cli="helper"))
    plugin = make_plugin(
        tmp_path, [case("A")], verify_env=lambda *_: bool(ready) and ready.pop(),
        request_takeover=lambda *_: TakeoverRequest(goal="repair", tools=[], seconds=5, max_tool_calls=1),
    )
    for row in run(plugin, tmp_path, repeat=2)["results"]:
        assert (row["agent"], row["result_type"]) == ("done", "PassAfterRemediation")
        usage = tmp_path / "plugins" / "demo" / "reports" / row["run_id"] / "agent_usage"
        report = json.loads((usage / "cost-report.json").read_text(encoding="utf-8"))
        cost = report["per_case"][0]["agent_recovery"]
        assert (cost["calls"], cost["usage_status"]) == (1, "unavailable")
        assert "- usage: `unavailable`" in (usage / "cost-report.md").read_text(encoding="utf-8")
