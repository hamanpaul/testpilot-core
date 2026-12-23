"""Several rounds: when they stop, and what the summary keeps."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from testpilot.api import PreparedRun, fail
from testpilot.core.repeat import parse_duration, run_rounds
from tests.demo import case, make_plugin, run


def folder_of(root):
    (folder,) = (root / "plugins" / "demo" / "reports").glob("repeat-*")
    return folder


def summary_of(root):
    return json.loads((folder_of(root) / "summary.json").read_text(encoding="utf-8"))


def rounds_with(*results):
    """run_round of a plugin whose rounds end with the given result types; one more round is an error."""
    left = iter(results)

    def run_round(index):
        kind = next(left)
        row = {"result": "Fail" if kind else "Pass", "result_type": kind}
        return {"run_id": f"r{index}", "status": "ok", "overall": "FAIL" if kind else "PASS", "results": [row]}

    return run_round


def ticking(step):
    now = [0]

    def clock():
        now[0] += step
        return now[0]

    return clock


def in_round(number, act):
    """prepare_run that calls *act* with the cases of the given round."""
    count = [0]

    def prepare(self, _ids):
        count[0] += 1
        cases = self.discover_cases()
        return PreparedRun(cases=act(cases) if count[0] == number else cases)

    return prepare


# --- limits


@pytest.mark.parametrize(("text", "seconds"), [("90s", 90), ("45m", 2700), ("12h", 43200), ("2d", 172800), ("1h30m", 5400)])
def test_a_duration_is_read(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "0s", "5", "1h30", "-1s", "1h-30m", "1.5h", "1 h", "10x"])
def test_any_other_duration_is_refused(text):
    with pytest.raises(ValueError, match="use for example 90s, 45m, 12h, 1h30m") as caught:
        parse_duration(text)
    assert repr(text) in str(caught.value)


@pytest.mark.parametrize(("limit", "text"), [
    *(({"repeat": bad}, "repeat must be a whole number of at least 1") for bad in (0, -1, True, 1.5, "2")),
    *(({"duration": bad}, "duration must be more than zero") for bad in (0, -1, float("nan"))),
])
def test_a_limit_without_a_meaning_is_refused_before_any_round(limit, text):
    with pytest.raises(ValueError, match=text):
        run_rounds(rounds_with(), plugin=None, plugin_name="demo", **limit)


@pytest.mark.parametrize(("limits", "rounds", "reason"), [
    ({"repeat": 3}, 3, "requested rounds done"),
    ({"duration": 25}, 3, "duration reached"),
    ({"duration": 1}, 1, "duration reached"),
    ({"repeat": 2, "duration": 25}, 2, "requested rounds done"),
    ({"repeat": 9, "duration": 25}, 3, "duration reached"),
])
def test_the_first_limit_that_is_reached_ends_the_rounds(limits, rounds, reason):
    result = run_rounds(rounds_with(*[""] * rounds), plugin=None, plugin_name="demo", clock=ticking(10), **limits)
    assert (result["round_counts"], result["reason"], result["overall"]) == ({"Pass": rounds}, reason, "PASS")


@pytest.mark.parametrize(("stop_on_fail", "kinds", "reason"), [
    (True, ["FailEnv", "FailConfig", "Inconclusive", "FailTest"], "round 4 had a FailTest"),
    (False, ["FailTest", "FailEnv", "", "", "", ""], "requested rounds done"),
])
def test_only_a_test_failure_stops_and_only_when_asked_for(stop_on_fail, kinds, reason):
    result = run_rounds(
        rounds_with(*kinds), plugin=None, plugin_name="demo", repeat=6, stop_on_fail=stop_on_fail
    )
    assert (result["reason"], result["status"], result["overall"]) == (reason, "ok", "FAIL")
    assert len(result["results"]) == len(kinds)


def test_an_early_stop_is_never_a_pass_whatever_the_round_says():
    said = {"run_id": "r1", "status": "aborted", "overall": "PASS", "reason": "x", "results": [{"result": "Pass"}]}
    result = run_rounds(lambda _index: said, plugin=None, plugin_name="demo", repeat=1)
    assert (result["round_counts"], result["overall"]) == ({"Pass": 1}, "FAIL")


def test_an_environment_failure_does_not_hide_a_test_failure_of_the_same_round(tmp_path):
    plugin = make_plugin(tmp_path, verify_env=lambda c, *_: c["id"] == "B", evaluate=False)
    result = run(plugin, tmp_path, repeat=3, stop_on_fail=True)
    assert [row["result_type"] for row in result["results"]] == ["FailEnv", "FailTest"]
    assert (result["round_counts"], result["reason"]) == ({"FailTest": 1}, "round 1 had a FailTest")


def test_an_abort_ends_the_repeat(tmp_path):
    setup = {"setup_env": lambda c, *_: fail(c, "FailEnv", "no answer", reason_code="bench_dead", abort_run=True)}
    result = run(make_plugin(tmp_path, **setup), tmp_path, repeat=5)
    assert (result["status"], result["reason"]) == ("aborted", "round 1 aborted: bench_dead")
    assert (result["overall"], result["round_counts"]) == ("FAIL", {"FailEnv": 1})


# --- what is on disk


def test_the_summary_is_on_disk_after_every_round(tmp_path):
    seen = []

    def look(cases):
        seen.append(summary_of(tmp_path))
        return cases

    run(make_plugin(tmp_path, [case("A")], prepare_run=in_round(2, look)), tmp_path, repeat=2)
    last = summary_of(tmp_path)
    assert (seen[0]["status"], seen[0]["overall"], seen[0]["round_counts"]) == ("running", "FAIL", {"Pass": 1})
    assert last.pop("started_at") and last.pop("finished_at")
    assert last == {
        "plugin_name": "demo", "run_id": folder_of(tmp_path).name, "status": "ok", "overall": "PASS",
        "reason": "requested rounds done", "round_counts": {"Pass": 2}, "unfinished_case_ids": [], "same_source": True,
    }


def test_counts_come_from_the_verdicts_and_from_nothing_else(tmp_path):
    cases = [case("A", result="Pass", result_type="FailEnv", bands=["5g"]), case("B", result="Fail")]
    plugin = make_plugin(tmp_path, cases, evaluate=lambda c, *_: c["id"] == "B")
    assert run(plugin, tmp_path, repeat=2)["round_counts"] == {"FailTest": 2}
    rows = [json.loads(line) for line in (folder_of(tmp_path) / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(row["case_id"], row["round"], row["result"]) for row in rows] == [
        ("A", 1, "Fail"), ("B", 1, "Pass"), ("A", 2, "Fail"), ("B", 2, "Pass"),
    ]
    assert [row["run_id"] for row in rows] == sorted(
        path.name for path in folder_of(tmp_path).parent.iterdir() if path != folder_of(tmp_path) for _ in "AB"
    )


@pytest.mark.parametrize("change", [
    lambda row: row.update(result="Pass", result_type=""),
    lambda row: row.pop("result"),
    lambda row: row.update(fw="1.2"),
], ids=["sets another result", "takes the result away", "adds a key"])
def test_report_fields_cannot_change_the_evidence(tmp_path, change):
    def fields(_self, row):
        if row:
            change(row)
        return row or {}

    path = tmp_path / "own.md"
    path.write_text("{{status}}\n{{#failures}}\n{{case_id}}\n{{/failures}}\n", encoding="utf-8")
    plugin = make_plugin(tmp_path, [case("A")], evaluate=False, report_template=lambda _self: path, report_fields=fields)
    result = run(plugin, tmp_path, repeat=3, stop_on_fail=True)
    assert (result["reason"], result["round_counts"]) == ("round 1 had a FailTest", {"FailTest": 1})
    (line,) = (folder_of(tmp_path) / "results.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["result"] == "Fail" and "fw" not in json.loads(line)
    assert Path(result["report_path"]).read_text(encoding="utf-8") == "ok\nA\n"


def test_a_case_left_out_in_an_early_round_is_named_at_the_end(tmp_path):
    def runner(context):
        for selected in context.cases:
            if not (selected["id"] == "B" and context.round == 1):
                context.run_case(selected)

    result = run(make_plugin(tmp_path, runner=runner), tmp_path, repeat=2)
    assert (result["overall"], result["round_counts"]) == ("FAIL", {"Incomplete": 1, "Pass": 1})
    assert summary_of(tmp_path)["unfinished_case_ids"] == ["B"]
    assert "- Not run: B\n" in Path(result["report_path"]).read_text(encoding="utf-8")


def test_a_comment_no_file_can_hold_is_kept_in_every_round(tmp_path):
    plugin = make_plugin(tmp_path, [case("A")], evaluate=lambda c, *_: fail(c, "FailTest", "\udcff boot"))
    assert run(plugin, tmp_path, repeat=2)["round_counts"] == {"FailTest": 2}
    lines = (folder_of(tmp_path) / "results.jsonl").read_text(encoding="utf-8").splitlines()
    assert [r"\udcff boot" in line for line in lines] == [True, True]


def edit(root):
    (root / "limits.txt").write_text("7", encoding="utf-8")


@pytest.mark.parametrize(("number", "act", "same"), [
    (0, None, True),
    (2, lambda root, cases: edit(root) or cases, False),
    (1, lambda root, cases: edit(root) or cases, False),
    (2, lambda root, cases: [cases[0], case("B", limit=7)], False),
    (2, lambda root, cases: cases[:1], False),
], ids=["nothing changed", "file changed in round 2", "file changed in round 1", "other case", "fewer cases"])
def test_the_summary_says_whether_all_rounds_ran_the_same_code_and_cases(tmp_path, number, act, same):
    (tmp_path / "limits.txt").write_text("5", encoding="utf-8")
    plugin = make_plugin(tmp_path, prepare_run=in_round(number, lambda cases: act(tmp_path, cases)))
    assert run(plugin, tmp_path, repeat=3)["overall"] == "PASS"
    assert summary_of(tmp_path)["same_source"] is same


def test_a_broken_report_hook_costs_only_the_report_of_the_repeat(tmp_path):
    def template(_self):
        raise FileNotFoundError

    result = run(make_plugin(tmp_path, report_template=template), tmp_path, repeat=2)
    assert (result["overall"], result["report_error"]) == ("PASS", "report_template: FileNotFoundError")
    assert result["report_path"] == str(folder_of(tmp_path) / "report.md")
    assert "Template not used. report_template: FileNotFoundError" in Path(result["report_path"]).read_text(encoding="utf-8")


@pytest.mark.parametrize(("during", "ended"), [
    # Two rounds write a report each, then the repeat writes its own.
    (2, ("interrupted", "FAIL", {"Pass": 1, "Incomplete": 1})),
    (3, ("ok", "PASS", {"Pass": 2})),
])
def test_ctrl_c_while_a_report_is_written_leaves_a_final_summary(tmp_path, during, ended):
    reports = []

    def template(_self):
        reports.append(1)
        if len(reports) == during:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run(make_plugin(tmp_path, report_template=template), tmp_path, repeat=2)
    summary = summary_of(tmp_path)
    assert (summary["status"], summary["overall"], summary["round_counts"]) == ended
    assert summary["finished_at"]


def test_a_round_that_ends_before_its_cases_are_known_ends_the_repeat(tmp_path):
    with pytest.raises(ValueError):
        run(make_plugin(tmp_path, discover_cases=lambda _self: int("x")), tmp_path, repeat=2)
    summary = summary_of(tmp_path)
    assert (summary["status"], summary["overall"], summary["reason"]) == ("error", "FAIL", "round 1 error: ValueError")
    assert summary["same_source"] is False


def test_a_repeat_that_cannot_start_leaves_no_folder_and_says_why():
    def run_round(_index):
        raise PermissionError

    with pytest.raises(PermissionError) as caught:
        run_rounds(run_round, plugin=None, plugin_name="demo", repeat=3)
    result = caught.value.run_payload
    assert (result["status"], result["overall"], result["artifact_dir"]) == ("error", "FAIL", "")
    assert result["reason"] == "round 1 error: PermissionError"
