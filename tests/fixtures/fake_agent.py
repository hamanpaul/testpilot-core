"""A stand-in for an agent CLI.

Inside the sandbox this file is the program: it runs its first argument, Python code that uses the
functions below. In a test, ``FakeCli(code)`` takes the place of the adapter that starts a real CLI.
"""

import json
import os  # noqa: F401  used by the code that a test hands over
import signal
import socket
import subprocess
import sys
import time


def say(**event):
    print(json.dumps(event), flush=True)


def init(model="m", tools=("mcp__board__fix",)):
    """The first line of a CLI that states its model and the tools it offers."""
    say(type="system", subtype="init", model=model, tools=list(tools))


def send(name="fix", **arguments):
    """Send one tool call; the returned stream gives the answer."""
    client = socket.socket(socket.AF_UNIX)
    client.connect("/agent/io/tool.sock")
    stream = client.makefile("rwb", 0)
    stream.write(json.dumps({"id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}).encode() + b"\n")
    return stream


def call(name="fix", **arguments):
    return json.loads(send(name, **arguments).readline())["result"]["content"][0]["text"]


def leave_a_call_behind(name="fix", **arguments):
    """Send a call, give core the time to start it, and go on without the answer."""
    send(name, **arguments)
    time.sleep(0.2)


def relay_call(name="fix", **arguments):
    """The same through the MCP server that real CLIs start."""
    relay = subprocess.Popen(
        ["/usr/bin/python3", "-I", "/agent/inside.py", "relay", "/agent/io/tool.sock"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )
    for number, (method, params) in enumerate((
        ("initialize", {"protocolVersion": "2025-06-18"}), ("tools/list", {}),
        ("tools/call", {"name": name, "arguments": arguments}),
    )):
        relay.stdin.write(json.dumps({"id": number, "method": method, "params": params}).encode() + b"\n")
        relay.stdin.flush()
        answer = json.loads(relay.stdout.readline())["result"]
    return answer["content"][0]["text"]


def wait():
    """Do nothing until somebody ends this process."""
    signal.pause()


def error_of(function, *arguments):
    """The number of the OSError that *function* gives, 0 when it works."""
    try:
        function(*arguments)
    except OSError as exc:
        return exc.errno
    return 0


class FakeCli:
    """Used like ``testpilot.takeover.agents.Agent``. *code* is what the CLI does."""

    cli = "fake"

    def __init__(self, code, **launch):
        self.code, self.changes, self.launches = code, launch, 0

    def launch(self, tools, seconds, **options):
        from pathlib import Path

        from testpilot.takeover import Launch, agents

        self.launches += 1
        settings = {"model": "m", "effort": "max"}
        report = agents._claude(Path(sys.executable).resolve(), settings, tools)["report"]
        return Launch(**{
            "cli": self.cli, "version": "1.2.3", "reports": "m", "report": report, **settings,
            "argv": ["/usr/bin/python3", "-I", "/opt/agent.py", self.code, "{goal}"],
            "read_only": [(__file__, "/opt/agent.py")], **self.changes,
        })


if __name__ == "__main__":
    exec(sys.argv[1])  # noqa: S102  a test wrote it
