"""The take-over as part of a run: real engine, real sandbox, a stand-in for the CLI."""

from __future__ import annotations

import json
import os
import signal
import threading

import pytest

from testpilot.core import orchestrator
from testpilot.core.results import OutcomeUnknown, fail
from testpilot.takeover import AgentTool, StopTakeover, TakeoverRequest, session
from testpilot.takeover.sandbox import Refused
from tests.demo import case, make_plugin, only_run, run, stored
from tests.fixtures.fake_agent import FakeCli

REPAIR = "init(); call()"


def set_attempts(folder, number):
    (folder / "agent-config.yaml").write_text(f"execution: {{retry: {{max_attempts: {number}, backoff_seconds: 0}}}}")


class Bench:
    """A board that is down until the agent's tool brings it up, and a plugin that asks for help."""

    def __init__(self, folder, monkeypatch, code=REPAIR, fix=None, cases="A", broken="verify_env", tries=1, **request):
        self.up, self.root, self.failures, self.agent = False, folder, [], FakeCli(code)
        monkeypatch.setattr(orchestrator, "enabled_agent", lambda: self.agent)
        limits = {"seconds": 20, "max_tool_calls": 3, "call_seconds": 5, **request}

        def bring_up(_arguments):
            self.up = True
            return "link up"

        def ask(plugin, runtime_case, failure, _topology):
            plugin.calls.append(f"ask:{runtime_case['id']}")
            self.failures.append(failure)
            tool = AgentTool("fix", "Bring the link up", {"type": "object"}, fix or bring_up)
            return TakeoverRequest("bring port 2 up", [tool], **limits)

        hooks = {broken: lambda runtime_case, _topology: self.up, "request_takeover": ask}
        set_attempts(folder, tries)
        self.plugin = make_plugin(folder, [case(case_id) for case_id in cases], **hooks)

    def run(self, **options):
        self.result = run(self.plugin, self.root, **options)
        self.run_json, self.rows = stored(only_run(self.root))
        return self.rows[0]

    @property
    def calls(self):
        return " ".join(call.replace("_env", "").replace("_step", "") for call in self.plugin.calls)

    def audit(self, case_id="A"):
        return json.loads((only_run(self.root) / "agent_takeover" / f"{case_id}.json").read_text())

    def recovered(self):
        return self.result["tier2_remediation"]["agent_recovered_case_ids"]

    def report(self):
        return next(only_run(self.root).glob("*.md")).read_text()


@pytest.fixture
def bench(bwrap, tmp_path, monkeypatch):
    return lambda *args, **options: Bench(tmp_path, monkeypatch, *args, **options)


def outcome(row):
    return row["result"], row["result_type"], row["agent"]


@pytest.mark.parametrize("asks", [True, False])
def test_without_a_cli_nothing_changes(tmp_path, asks):
    """No agents.yaml and no hook give the same run."""
    hook = {"request_takeover": lambda *_: pytest.fail("asked")} if asks else {}
    set_attempts(tmp_path, 1)
    plugin = make_plugin(tmp_path, [case("A")], verify_env=False, **hook)
    run(plugin, tmp_path)
    _, (row,) = stored(only_run(tmp_path))
    assert outcome(row) == ("Fail", "FailEnv", "")
    assert plugin.calls == ["setup_env:A", "verify_env:A", "teardown:A"]
    assert not (only_run(tmp_path) / "agent_takeover").exists()


@pytest.mark.parametrize("broken, before", [("setup_env", "setup:A"), ("verify_env", "setup:A verify:A")])
def test_repaired_environment_continues_the_same_attempt(bench, broken, before):
    board = bench(broken=broken)
    row = board.run()
    assert board.calls == f"{before} ask:A verify:A execute:A evaluate:A teardown:A"
    assert outcome(row) == ("Pass", "PassAfterRemediation", "done")
    assert row["attempts_used"] == 1
    assert board.failures[0]["phase"] == broken
    audit = board.audit()
    assert (audit["cli"], audit["end_reason"], [call["tool"] for call in audit["tool_calls"]]) == ("fake", "done", ["fix"])
    assert "A (done)" in board.report()
    assert board.recovered() == ["A"]


def test_no_agent_starts_on_a_bench_that_is_ready(bench):
    board = bench(cases="AB")
    board.up = True
    board.run()
    assert [outcome(row) for row in board.rows] == [("Pass", "", "")] * 2
    assert (board.failures, board.agent.launches) == ([], 0)


def test_a_claim_without_verify_does_not_continue(bench):
    """The agent says it is done; only verify_env decides."""
    board = bench(fix=lambda _arguments: "ok")
    assert outcome(board.run()) == ("Fail", "FailEnv", "done")
    assert board.calls == "setup:A verify:A ask:A verify:A teardown:A"
    assert board.rows[0]["comment"] == "environment still not ready after agent take-over"


def test_a_plugin_cannot_turn_a_failed_repair_into_its_own_verdict(bench):
    board = bench()
    board.plugin.__class__.verify_env = lambda _self, runtime_case, topology: fail(
        runtime_case, "FailConfig", "port down", reason_code="port_down")
    assert outcome(board.run()) == ("Fail", "FailEnv", "done")
    assert (board.failures[0]["comment"], board.failures[0]["reason_code"]) == ("port down", "port_down")


def give_up(_arguments):
    raise StopTakeover("console_busy")


@pytest.mark.parametrize("code, fix, end_reason", [
    ("init(); wait()", None, "timeout"),
    ("init()\nwhile True: call()", lambda _: "ok", "tool_budget"),
    ("init()\nwhile True: print('x' * 65536)", None, "output_limit"),
    ("call(); sys.exit(1)", None, "agent_error"),
    ("init(); call()", give_up, "console_busy"),
])
def test_every_bad_end_is_fail_env_and_leaves_no_process(bench, code, fix, end_reason):
    """Also when a tool has repaired the board: after a bad end nobody knows what else was done."""
    board = bench(code, fix, cases="AB", seconds=0.5 if end_reason == "timeout" else 20)
    row = board.run()
    assert outcome(row) == ("Fail", "FailEnv", end_reason)
    assert row["comment"] == f"agent take-over ended: {end_reason}"
    assert board.calls.startswith("setup:A verify:A ask:A teardown:A setup:B")
    assert (board.run_json["status"], board.audit()["survivors"], board.recovered()) == ("ok", [], [])


def test_an_agent_that_cannot_start_is_told_apart_from_one_that_answers_badly(bench):
    board = bench("init('other model')", cases="AB")
    started = board.agent.launch

    def launch(tools, seconds):
        if len(board.failures) == 1:
            raise Refused("fake is not installed")
        return started(tools, seconds)

    board.agent.launch = launch
    board.run()
    assert [outcome(row) for row in board.rows] == [("Fail", "FailEnv", "refused"), ("Fail", "FailEnv", "agent_error")]
    assert (board.audit("A")["detail"], board.audit("B")["detail"]) == (
        "fake is not installed", "asked for model m, the CLI reported other model",
    )
    assert "B (agent_error)" in board.report()
    assert "A (refused)" not in board.report()  # nobody took over


def test_the_agent_is_asked_once_per_case_and_every_case_has_its_record(bench):
    board = bench("init(); sys.exit(1)", cases=["A", "B/1"], tries=3)
    board.run()
    assert [call for call in board.plugin.calls if call.startswith("ask")] == ["ask:A", "ask:B/1"]
    assert [row["attempts_used"] for row in board.rows] == [3, 3]
    assert board.agent.launches == 2
    assert len(list((only_run(board.root) / "agent_takeover").iterdir())) == 2


def test_a_plugin_that_does_not_ask_keeps_its_result(bench):
    board = bench()
    board.plugin.__class__.request_takeover = lambda *_: None
    assert outcome(board.run()) == ("Fail", "FailEnv", "")
    assert not (only_run(board.root) / "agent_takeover").exists()


def test_a_wrong_answer_of_the_plugin_is_named(bench):
    board = bench()
    board.plugin.__class__.request_takeover = lambda *_: {"goal": "x"}
    assert board.run()["comment"].endswith("request_takeover must return None or a TakeoverRequest, got dict")
    assert board.agent.launches == 0


@pytest.mark.parametrize("answer", [
    lambda runtime_case: fail(runtime_case, "FailEnv", "no bench", abort_run=True),
    lambda runtime_case: {"success": False, "transport_result": {"outcome": "unknown"}},
])
def test_no_agent_works_on_a_bench_that_nobody_may_touch(bench, answer):
    board = bench()
    board.plugin.__class__.verify_env = lambda _self, runtime_case, topology: answer(runtime_case)
    board.run()
    assert board.run_json["status"] == "aborted"
    assert board.failures == []


def test_the_mark_stays_when_verify_raises_after_the_take_over(bench):
    board = bench()

    def verify(_self, _case, topology):
        if board.up:
            raise RuntimeError("console gone")
        return False

    board.plugin.__class__.verify_env = verify
    row = board.run()
    assert (row["result"], row["agent"]) == ("Fail", "done")


def lost(_arguments):
    raise OutcomeUnknown("no answer after reboot")


def assert_aborted(board, comment):
    """Nothing touches the bench after a command whose outcome nobody knows."""
    assert outcome(board.rows[0]) == ("Fail", "FailEnv", "outcome_unknown")
    assert comment in board.rows[0]["comment"]
    assert board.run_json["status"] == "aborted"
    assert board.calls == "setup:A verify:A ask:A"
    assert board.audit()["end_reason"] == "outcome_unknown"


@pytest.mark.parametrize("code", [REPAIR, "init(tools=['Bash']); call()", r"init(); call(text='\ud83d')"])
def test_an_unknown_outcome_ends_the_run_without_teardown(bench, code):
    board = bench(code, lost, cases="AB")
    board.run()
    assert_aborted(board, "no answer after reboot")


@pytest.mark.parametrize("ctrl_c", [False, True])
def test_a_command_that_still_runs_ends_the_run_without_teardown(bench, ctrl_c):
    release = threading.Event()

    def slow(_arguments):
        if ctrl_c:
            os.kill(os.getpid(), signal.SIGINT)
        release.wait(10)

    board = bench("init(); leave_a_call_behind()", slow, cases="AB", call_seconds=0.1)
    try:
        board.run()
    except KeyboardInterrupt:
        pytest.fail("the interrupt hid the unknown outcome")
    finally:
        release.set()
    assert_aborted(board, "an agent command is still running")


def test_ctrl_c_with_a_known_outcome_cleans_up_as_always(bench):
    def quick(_arguments):
        os.kill(os.getpid(), signal.SIGINT)
        return "ok"

    board = bench("init(); call(); wait()", quick, cases="AB")
    with pytest.raises(KeyboardInterrupt):
        board.run()
    assert json.loads((only_run(board.root) / "run.json").read_text())["status"] == "interrupted"
    assert board.calls == "setup:A verify:A ask:A teardown:A"
    assert board.audit()["end_reason"] == "interrupted"


def test_a_full_disk_does_not_hide_an_unknown_outcome(bench, monkeypatch):
    def full(_path, _payload):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(session, "write_json", full)
    board = bench(REPAIR, lost)
    assert outcome(board.run()) == ("Fail", "FailEnv", "outcome_unknown")
    assert board.run_json["status"] == "aborted"
