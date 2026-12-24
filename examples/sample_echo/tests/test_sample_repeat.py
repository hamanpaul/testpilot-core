"""Repeating a run (#73), shown with the sample plugin and without hardware."""
import json
import time

import pytest

from testpilot_sample_echo.plugin import Plugin


class Sample(Plugin):
    plugin_root = Plugin().plugin_root  # a subclass in another file would look for cases next to that file


class Rounds(Sample):
    """Does *act* in the setup of the given round."""

    def __init__(self, at=0, act=None):
        self.round, self.at, self.act = 0, at, act

    def prepare_run(self, case_ids):
        self.round += 1
        return super().prepare_run(case_ids)

    def setup_env(self, case, topology):
        return self.act() if self.round == self.at else True


def rows(result):
    return [(row["case_id"], row["round"], row["result"], row["result_type"]) for row in result["results"]]


def test_count_runs_exactly_that_many_rounds(run):
    result = run(Plugin(), repeat=3)
    assert rows(result) == [("echo-hello", number, "Pass", "") for number in (1, 2, 3)]
    assert (result["overall"], result["reason"]) == ("PASS", "requested rounds done")


def test_no_round_starts_after_the_time_limit(run):
    class Slow(Sample):
        def setup_env(self, case, topology):
            time.sleep(0.05)
            return True

    result = run(Slow(), duration=0.12)
    assert result["reason"] == "duration reached"
    assert 1 <= len(result["results"]) <= 3  # three rounds take 0.15 s, so there is no fourth


def test_an_environment_failure_does_not_stop_later_rounds(run):
    result = run(Rounds(at=2, act=lambda: False), repeat=3)
    assert [row[2:] for row in rows(result)] == [("Pass", ""), ("Fail", "FailEnv"), ("Pass", "")]
    assert result["round_counts"] == {"Pass": 2, "FailEnv": 1}
    assert (result["status"], result["overall"]) == ("ok", "FAIL")


def test_a_plugin_with_its_own_runner_can_repeat(run):
    class Runner:
        def run(self, context):
            for case in context.cases:
                context.run_case(case)

    class Own(Sample):
        def create_runner(self):
            return Runner()

    assert rows(run(Own(), repeat=2)) == [("echo-hello", 1, "Pass", ""), ("echo-hello", 2, "Pass", "")]


def test_an_interrupt_keeps_the_finished_rounds(run):
    def interrupt():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt) as caught:
        run(Rounds(at=2, act=interrupt), repeat=3)
    result = caught.value.run_payload
    assert rows(result) == [("echo-hello", 1, "Pass", "")]
    assert (result["status"], result["overall"], result["unfinished_case_ids"]) == ("interrupted", "FAIL", ["echo-hello"])
    report = open(result["report_path"], encoding="utf-8").read()
    assert "- Status: interrupted" in report and "- Not run: echo-hello" in report


def test_without_options_there_is_one_round_and_no_summary(run):
    result = run(Plugin())
    assert rows(result) == [("echo-hello", 1, "Pass", "")]
    assert [path.name for path in result["folder"].parent.iterdir()] == [result["run_id"]]
    assert json.loads((result["folder"] / "run.json").read_text(encoding="utf-8"))["round"] == 1
