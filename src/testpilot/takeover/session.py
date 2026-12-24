"""One supervised agent session: start it, watch it, take everything back, prove it ended."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import contextlib
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import secrets
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from typing import Any

from testpilot.core.run_context import write_json
from testpilot.takeover import sandbox
from testpilot.takeover.egress import Egress
from testpilot.takeover.sandbox import Launch, Refused
from testpilot.takeover.tools import AgentTool, ToolServer

log = logging.getLogger(__name__)

MAX_OUTPUT = 2_000_000
START_SECONDS, PROBE_SECONDS, END_SECONDS = 10, 20, 10


@dataclass(frozen=True)
class TakeoverRequest:
    """What a plugin asks for. Core adds the CLI, the sandbox and the audit record."""

    goal: str
    tools: Sequence[AgentTool]
    seconds: float
    max_tool_calls: int
    call_seconds: float = 30.0  # the longest one tool call may take; core waits this long at the end
    hidden_paths: Sequence[str] = ()


@dataclass
class TakeoverResult:
    end_reason: str
    audit: dict[str, Any]

    @property
    def completed(self) -> bool:
        return self.end_reason == "done"

    def summary(self) -> dict[str, Any]:
        return {"cli": self.audit["cli"], "end_reason": self.end_reason}


def _line(stream: Any, seconds: float) -> bytes:
    return stream.readline() if select.select([stream], [], [], seconds)[0] else b""


def _reason(stream: Any) -> str:
    """The last line that a sandbox that cannot start has printed, as the end of a message."""
    said = os.read(stream.fileno(), 65536) if select.select([stream], [], [], 0)[0] else b""
    line = said.decode(errors="replace").strip().rpartition("\n")[2]
    return f": {line}" if line else ""


def run_session(request: TakeoverRequest, agent: Any, audit_file: Path, **options: Any) -> TakeoverResult:
    """Run one agent and always leave *audit_file*, also when the operator interrupts."""
    started, output = time.monotonic(), bytearray()
    audit: dict[str, Any] = {
        "cli": agent.cli, "version": "", "model": "", "effort": "", "end_reason": "refused", "detail": "",
        "seconds": 0.0, "probes": {}, "survivors": [], "egress": [], "tool_calls": [], "reported_model": "",
        "reported_effort": "",
        "other_tools": [], "usage": "unavailable",
    }
    try:
        launch = agent.launch([tool.name for tool in request.tools], request.seconds, **options)
        audit.update(version=launch.version, model=launch.model, effort=launch.effort)
        with contextlib.ExitStack() as cleanup:
            _supervise(request, launch, audit, output, started, cleanup)
        with contextlib.suppress(Exception):
            audit.update(launch.report(bytes(output)))
        if audit["end_reason"] == "outcome_unknown":
            pass  # final, whatever the CLI printed
        elif audit["other_tools"]:
            audit.update(end_reason="agent_error", detail=f"the CLI offered or tried other tools: {', '.join(audit['other_tools'])}")
        elif not audit["reported_model"].startswith(launch.reports) and audit["end_reason"] == "done":
            said = audit["reported_model"] or "nothing"
            audit.update(end_reason="agent_error", detail=f"asked for model {launch.model}, the CLI reported {said}")
        elif audit["reported_effort"] not in ("", launch.effort) and audit["end_reason"] == "done":
            audit.update(end_reason="agent_error", detail=f"asked for effort {launch.effort}, the CLI used {audit['reported_effort']}")
    except Refused as exc:
        audit["detail"] = str(exc)
    except BaseException as exc:
        if audit["end_reason"] != "outcome_unknown":  # that one is final, also after Ctrl-C
            if not isinstance(exc, Exception):
                raise
            audit.update(
                end_reason="refused" if audit["end_reason"] == "refused" else "agent_error", detail=type(exc).__name__
            )
    finally:
        audit["seconds"] = round(time.monotonic() - started, 2)
        try:
            write_json(audit_file, audit)
        except Exception as exc:  # a full disk must not change how the session ended
            log.error("no audit record of the take-over: %s", type(exc).__name__)
    return TakeoverResult(audit["end_reason"], audit)


def _supervise(
    request: TakeoverRequest, launch: Launch, audit: dict[str, Any], output: bytearray, started: float,
    cleanup: contextlib.ExitStack,
) -> None:
    work = Path(tempfile.mkdtemp(prefix="testpilot-agent-"))
    cleanup.callback(shutil.rmtree, work, ignore_errors=True)
    io = work / "io"
    io.mkdir()
    # Live targets on the host: the probes must fail to reach every one of them.
    marker = secrets.token_hex(16)
    canary = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()", marker], stdin=subprocess.PIPE,
        start_new_session=True,  # Ctrl-C is not for it
    )
    cleanup.callback(canary.wait)
    cleanup.callback(canary.stdin.close)
    tcp = cleanup.enter_context(socket.create_server(("127.0.0.1", 0)))
    for address in (f"{work}/canary.sock", "\0" + marker):
        target = cleanup.enter_context(socket.socket(socket.AF_UNIX))
        target.bind(address)
        target.listen(1)
    egress = Egress(str(io / "egress.sock"), launch.hosts)
    cleanup.callback(egress.close)
    audit["egress"] = egress.log

    process, status, inside = _start(launch, io, cleanup)
    errors = bytearray()
    server: ToolServer | None = None
    try:
        try:
            inside.update(sandbox.namespaces(json.loads(_line(status, START_SECONDS))["child-pid"]))
        except (OSError, ValueError):  # no child, or it has already failed
            raise Refused(f"the sandbox did not start{_reason(process.stderr)}") from None
        own = sandbox.namespaces("self")
        shared = sorted(name for name in inside if inside[name] == own[name])
        if shared:
            raise Refused(f"namespace shared with the host: {', '.join(shared)}")
        hidden = [f"{work}/canary.sock", str(Path(sandbox.__file__).parents[1]), *map(str, request.hidden_paths)]
        plan = {
            "marker": marker, "unix_canary": hidden[0], "tcp_canary": tcp.getsockname()[1], "hidden": hidden,
            "env": sorted(sandbox.environment(launch.env)), "egress": "/agent/io/egress.sock",
            "mounts": sandbox.expected_mounts(launch.read_only, launch.files),
            "argv": [request.goal if word == "{goal}" else word for word in launch.argv],
        }
        with contextlib.suppress(BrokenPipeError):  # then there is no report either
            process.stdin.write(json.dumps(plan).encode() + b"\n")
        audit["probes"] = json.loads(_line(process.stdout, PROBE_SECONDS) or b"{}")
        failed = sorted(name for name, value in audit["probes"].items() if value is not True)
        if failed or not audit["probes"]:
            raise Refused(f"probe not blocked: {', '.join(failed) or 'no report' + _reason(process.stderr)}")
        audit["end_reason"] = "interrupted"
        server = ToolServer(str(io / "tool.sock"), request.tools, request.max_tool_calls)
        audit["tool_calls"] = server.log
        process.stdin.write(b"go\n")
        process.stdin.close()
        audit["end_reason"] = _watch(process, server, output, errors, started + request.seconds)
    finally:
        # 1 refuse new calls, 2 kill the sandbox and prove it is empty, 3 wait for the call in flight.
        ended = audit["end_reason"]
        if server is not None:
            audit.update(end_reason="outcome_unknown", detail="interrupted before the agent was proven gone")
            server.refuse()
        audit["survivors"] = _kill(process, inside)
        running = server is not None and not server.wait(request.call_seconds)
        unknown = server.unknown if server is not None else ""
        if audit["survivors"] or running or unknown:
            audit["end_reason"] = "outcome_unknown"
            audit["detail"] = unknown or (
                "agent processes are still running" if audit["survivors"] else "an agent command is still running"
            )
        else:  # a tool may have given up after the CLI had ended by itself
            audit.update(end_reason=server.stop_reason if ended == "done" and server.stop_reason else ended, detail="")
            if ended == "agent_error":  # not in the record: this text may hold a path, an endpoint or a key
                log.error("%s failed: %s", audit["cli"], " ".join(errors[-500:].decode(errors="replace").split()))


def _start(launch: Launch, io: Path, cleanup: contextlib.ExitStack) -> tuple[Any, Any, dict[str, int]]:
    """Start bwrap. It also writes its exit code to the status pipe, so that stays open."""
    status_read, status_write = os.pipe()
    status = cleanup.enter_context(os.fdopen(status_read, "rb"))
    fds = [status_write]
    try:
        argv = sandbox.build_argv(launch, io, status_write, fds)
        process = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            pass_fds=fds, env={}, bufsize=0,
        )
    finally:
        for fd in fds:
            os.close(fd)
    for stream in (process.stdin, process.stdout, process.stderr):
        cleanup.callback(stream.close)
    return process, status, {}


def _kill(process: Any, inside: Mapping[str, int]) -> list[int]:
    """Kill everything in the sandbox. Return the host pids that are still in there.

    Killing bwrap alone is not enough: --die-with-parent is not armed yet when a start is
    refused early. Without a known namespace no agent was started, but Ctrl-C in those first
    milliseconds can leave a bwrap process that waits for ever with the agent's files in RAM.
    """
    process.kill()
    process.wait()
    if not inside or inside["pid"] == sandbox.namespaces("self")["pid"]:
        return []
    deadline = time.monotonic() + END_SECONDS
    while (alive := sandbox.processes_in(inside["pid"])) and time.monotonic() < deadline:
        for pid in alive:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        time.sleep(0.01)
    return alive


def _watch(process: Any, server: ToolServer, output: bytearray, errors: bytearray, deadline: float) -> str:
    streams = {process.stdout: output, process.stderr: errors}
    while streams:
        left = deadline - time.monotonic()
        if left <= 0:
            return "timeout"
        if server.stop_reason:
            return server.stop_reason
        for stream in select.select(streams, [], [], min(left, 0.2))[0]:
            data = os.read(stream.fileno(), 65536)
            if data:
                streams[stream].extend(data)
            else:
                del streams[stream]
        if len(output) + len(errors) > MAX_OUTPUT:
            return "output_limit"
    return server.stop_reason or ("agent_error" if process.wait(5) else "done")
