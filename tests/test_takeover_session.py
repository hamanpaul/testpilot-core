"""One session from the start to the proof that nothing of it is left. The sandbox is real, the CLI is not."""

from __future__ import annotations

import glob
import json
import os
import shutil
import signal
import socket
import tempfile
import threading
import time
from pathlib import Path

import pytest

from testpilot.core.results import OutcomeUnknown
from testpilot.takeover import AgentTool, StopTakeover, TakeoverRequest, run_session, session
from testpilot.takeover.sandbox import Refused
from tests.fixtures.fake_agent import FakeCli

pytestmark = pytest.mark.usefixtures("bwrap")
CALL = "init(); call(port=2); "
HALF_AN_EMOJI = r"'\ud83d'"


@pytest.fixture
def take_over(monkeypatch, tmp_path):
    """Run *code* as the agent. In the end the temp folder must be empty and the audit must be on disk."""
    folder = tempfile.mkdtemp()  # a unix socket below tmp_path would have too long a path
    monkeypatch.setattr(tempfile, "tempdir", folder)

    def go(code, fix=lambda arguments: "ok", *, goal="repair it", cli=None, **request):
        limits = {"seconds": 20, "max_tool_calls": 3, "call_seconds": 5, **request}
        tools = [AgentTool("fix", "Bring the link up", {"type": "object"}, fix)]
        try:
            result = run_session(TakeoverRequest(goal, tools, **limits), cli or FakeCli(code), tmp_path / "audit.json")
        except KeyboardInterrupt:
            pytest.fail("the interrupt hid how the session ended")
        assert os.listdir(folder) == []
        assert json.loads((tmp_path / "audit.json").read_text()) == result.audit
        assert result.audit["end_reason"] == result.end_reason
        return result

    yield go
    shutil.rmtree(folder)


def give(error):
    def fix(_arguments):
        raise error
    return fix


def test_a_good_session(take_over):
    calls = []
    result = take_over(
        "init(); assert sys.stdin.read() == ''; relay_call(goal=sys.argv[2]); say(type='result', modelUsage={'m': 7})",
        lambda arguments: calls.append(arguments) or "link up", goal="-p {goal} 'x'",
    )
    assert result.completed and result.summary() == {"cli": "fake", "end_reason": "done"}
    assert calls == [{"goal": "-p {goal} 'x'"}]
    audit = result.audit
    assert (audit["cli"], audit["version"], audit["model"], audit["effort"]) == ("fake", "1.2.3", "m", "max")
    assert (audit["detail"], audit["reported_model"], audit["usage"], audit["survivors"]) == ("", "m", {"m": 7}, [])
    assert audit["probes"] and all(value is True for value in audit["probes"].values())
    assert [(call["tool"], call["ok"]) for call in audit["tool_calls"]] == [("fix", True)]
    assert audit["egress"] == [{"host": "denied.invalid", "allowed": False}]  # the probe
    assert 0 < audit["seconds"] < 20


@pytest.mark.parametrize("code, end_reason, detail", [
    ("init(); wait()", "timeout", ""),
    ("init()\nwhile True: call()", "tool_budget", ""),
    ("init()\nwhile True: print('x' * 65536)", "output_limit", ""),
    ("init()\nwhile True: print('x' * 65536, file=sys.stderr)", "output_limit", ""),
    ("init(); sys.exit(3)", "agent_error", ""),
    ("init(); print('Warning: old', file=sys.stderr)", "done", ""),
    ("init('other')", "agent_error", "asked for model m, the CLI reported other"),
    ("call()", "agent_error", "asked for model m, the CLI reported nothing"),
    ("init(tools=['Read', 'mcp__board__fix', 'Bash'])", "agent_error", "the CLI offered or tried other tools: Bash, Read"),
    ("init(model=5)", "agent_error", "AttributeError"),
    ("init(tools=[1, 2])", "agent_error", "TypeError"),
    ("init(); print('{'); call()", "agent_error", "asked for model m, the CLI reported nothing"),
])
def test_a_session_that_went_wrong_has_its_own_end_reason(take_over, code, end_reason, detail):
    result = take_over(code, seconds=0.5 if end_reason == "timeout" else 20)
    assert (result.end_reason, result.audit["detail"], result.audit["survivors"]) == (end_reason, detail, [])
    assert result.completed is (end_reason == "done")


def test_the_text_of_a_cli_that_fails_is_logged_and_not_recorded(take_over, caplog):
    result = take_over("init(); sys.exit('x' * 9000 + ' Error: not\\n signed in at https://host')")
    assert (result.end_reason, result.audit["detail"]) == ("agent_error", "")
    assert [record.getMessage() for record in caplog.records] == ["fake failed: " + "x" * 461 + " Error: not signed in at https://host"]
    assert "https://host" not in json.dumps(result.audit)


@pytest.mark.parametrize("stated, end_reason, detail", [
    ("max", "done", ""), ("", "done", ""), ("high", "agent_error", "asked for effort max, the CLI used high"),
])
def test_an_effort_that_the_cli_lowered_is_no_success(take_over, stated, end_reason, detail):
    said = {"reported_model": "m", "reported_effort": stated}
    result = take_over("", cli=FakeCli("call()", report=lambda _output: said))
    assert (result.end_reason, result.audit["detail"]) == (end_reason, detail)


@pytest.mark.parametrize("error, end_reason, detail", [
    (StopTakeover(), "done", ""),
    (StopTakeover("console_busy"), "console_busy", ""),
    (OutcomeUnknown("no answer after reboot"), "outcome_unknown", "no answer after reboot"),
])
def test_a_tool_can_end_the_session(take_over, error, end_reason, detail):
    result = take_over(CALL + "wait()", give(error))
    assert (result.end_reason, result.audit["detail"]) == (end_reason, detail)


def after_the_end(monkeypatch, then):
    """A tool that goes on only when the agent's processes are gone."""
    gone, kill = threading.Event(), session._kill

    def noted(*args):
        try:
            return kill(*args)
        finally:
            gone.set()

    def fix(_arguments):
        gone.wait(10)
        return then()

    monkeypatch.setattr(session, "_kill", noted)
    return fix


def test_a_tool_that_gives_up_after_the_cli_has_ended_is_heard(take_over, monkeypatch):
    result = take_over("init(); leave_a_call_behind()", after_the_end(monkeypatch, give_up))
    assert result.end_reason == "console_busy"


def give_up():
    raise StopTakeover("console_busy")


@pytest.mark.parametrize("init", ["init()", "init(tools=['Bash'])", "init(model=5)", "init(tools=[1])", "init('other')"])
def test_a_call_that_does_not_end_is_an_unknown_outcome_whatever_the_cli_says(take_over, init):
    release = threading.Event()
    try:
        result = take_over(f"{init}; leave_a_call_behind()", lambda _arguments: release.wait(10), call_seconds=0.1)
    finally:
        release.set()
    assert (result.end_reason, result.audit["detail"]) == ("outcome_unknown", "an agent command is still running")


@pytest.mark.parametrize("arguments, usage", [(HALF_AN_EMOJI, "{}"), ("0", f"{{'m': {HALF_AN_EMOJI}}}")])
def test_text_that_is_no_utf_8_does_not_lose_an_unknown_outcome(tmp_path, arguments, usage):
    code = f"init(); say(type='result', modelUsage={usage}); call(text={arguments}); wait()"
    tools = [AgentTool("fix", "", {"properties": {"text": {}}}, give(OutcomeUnknown("no answer")))]
    result = run_session(TakeoverRequest("g", tools, 20, 3), FakeCli(code), tmp_path / "audit.json")
    assert json.loads((tmp_path / "audit.json").read_text())["end_reason"] == result.end_reason == "outcome_unknown"


@pytest.mark.parametrize("fix, end_reason", [(give(OutcomeUnknown("lost")), "outcome_unknown"), (lambda _: "ok", "done")])
def test_a_record_that_cannot_be_written_does_not_change_the_end(tmp_path, caplog, fix, end_reason):
    tools = [AgentTool("fix", "", {"type": "object"}, fix)]
    (tmp_path / "audit.json").mkdir()
    result = run_session(TakeoverRequest("g", tools, 20, 3), FakeCli(CALL), tmp_path / "audit.json")
    assert result.end_reason == end_reason
    assert "no audit record of the take-over: IsADirectoryError" in caplog.text


@pytest.mark.parametrize("error, detail", [
    (Refused("fake is not installed"), "fake is not installed"),
    (OSError(8, "Exec format error", "/opt/somebody/bin/fake"), "OSError"),  # only the type: the text holds a path
])
def test_a_cli_that_cannot_start_is_refused(take_over, error, detail):
    def launch(*_args, **_options):
        raise error

    cli = FakeCli("")
    cli.launch = launch
    result = take_over("", cli=cli)
    assert (result.end_reason, result.audit["detail"], result.audit["probes"]) == ("refused", detail, {})


def test_a_temp_folder_with_a_path_that_is_too_long_is_refused(tmp_path, monkeypatch):
    deep = tmp_path / ("x" * 100)
    deep.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(deep))
    result = run_session(TakeoverRequest("g", [], 5, 3), FakeCli("init()"), tmp_path / "audit.json")
    assert (result.end_reason, result.audit["detail"], list(deep.iterdir())) == ("refused", "OSError", [])


def processes(text):
    """The processes of this machine with *text* in their command line."""
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if text.encode() in Path(f"/proc/{pid}/cmdline").read_bytes():
                found.append(int(pid))
        except OSError:
            pass
    return found


def test_a_process_that_left_its_group_and_ignores_sigterm_is_killed(take_over):
    seen, name = [], os.urandom(8).hex()
    code = f"""if True:
        init()  # {name}
        if os.fork() == 0:
            os.setsid()
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            if os.fork() == 0:
                os.close(1)
                os.close(2)
                call()
                wait()
            os._exit(0)
        os.wait()
        wait()"""

    def look(_arguments):
        seen.extend(processes(name))
        raise StopTakeover("seen")

    result = take_over(code, look)
    assert seen and processes(name) == []
    assert (result.end_reason, result.audit["survivors"]) == ("seen", [])


def test_processes_that_do_not_die_make_the_outcome_unknown(take_over, monkeypatch):
    nobody = 999_999_999
    monkeypatch.setattr(session.sandbox, "processes_in", lambda _namespace: [nobody])
    monkeypatch.setattr(session, "END_SECONDS", 0.05)
    result = take_over("init()")
    assert (result.end_reason, result.audit["survivors"]) == ("outcome_unknown", [nobody])
    assert result.audit["detail"] == "agent processes are still running"


def test_a_connection_to_the_tools_does_not_outlive_the_session(take_over):
    clients = []

    def fix(_arguments):
        clients.append(socket.socket(socket.AF_UNIX))
        (path,) = glob.glob(f"{tempfile.gettempdir()}/testpilot-agent-*/io/tool.sock")
        clients[0].connect(path)
        clients[0].sendall(b'{"id": 1, "method": "tools/list"}\n')
        return clients[0].recv(4) and "ok"

    assert take_over(CALL, fix).completed
    with clients[0] as client:
        client.settimeout(2)
        while client.recv(65536):
            pass  # the rest of the answer, then the end; a server that still runs gives TimeoutError


def test_the_canary_does_not_get_the_operator_s_ctrl_c(take_over):
    """A terminal sends the signal to the whole group, and the canary would print a traceback."""
    groups = []

    def fix(_arguments):
        children = [pid for pid in processes("sys.stdin.read()") if f"\nPPid:\t{os.getpid()}\n" in Path(f"/proc/{pid}/status").read_text()]
        groups.extend(os.getpgid(pid) == pid for pid in children)
        return "ok"

    take_over(CALL, fix)
    assert groups == [True]


def interrupt():
    os.kill(os.getpid(), signal.SIGINT)


def test_ctrl_c_ends_the_session_and_the_run(tmp_path):
    def fix(_arguments):
        interrupt()
        return "ok"

    tools = [AgentTool("fix", "", {"type": "object"}, fix)]
    with pytest.raises(KeyboardInterrupt):
        run_session(TakeoverRequest("g", tools, 20, 3), FakeCli(CALL + "wait()"), tmp_path / "audit.json")
    audit = json.loads((tmp_path / "audit.json").read_text())
    assert (audit["end_reason"], audit["detail"], audit["survivors"]) == ("interrupted", "", [])


@pytest.mark.parametrize("again", [False, True])
def test_ctrl_c_during_a_call_that_does_not_end_is_an_unknown_outcome(take_over, monkeypatch, again):
    release = threading.Event()
    wait_for_the_end = after_the_end(monkeypatch, lambda: again and (time.sleep(0.1), interrupt()))

    def fix(arguments):
        interrupt()
        wait_for_the_end(arguments)
        release.wait(10)

    try:
        result = take_over(CALL, fix, call_seconds=5 if again else 0.1)
    finally:
        release.set()
    said = "interrupted before the agent was proven gone" if again else "an agent command is still running"
    assert (result.end_reason, result.audit["detail"]) == ("outcome_unknown", said)


def test_ctrl_c_during_a_call_with_unknown_outcome(take_over):
    def fix(_arguments):
        interrupt()
        raise OutcomeUnknown("no answer after reboot")

    result = take_over(CALL + "wait()", fix)
    assert (result.end_reason, result.audit["detail"]) == ("outcome_unknown", "no answer after reboot")
