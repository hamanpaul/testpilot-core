"""The socket through which the agent reaches the plugin's tools. No sandbox, no agent."""

from __future__ import annotations

import json
import socket
import threading

import pytest

from testpilot.core.results import OutcomeUnknown
from testpilot.takeover import AgentTool, StopTakeover
from testpilot.takeover.tools import MAX_TEXT, ToolServer

SCHEMA = {"type": "object", "properties": {"port": {"type": "integer"}}}


class Client:
    def __init__(self, path):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.settimeout(5)
        self.socket.connect(path)
        self.stream = self.socket.makefile("rb")

    def ask(self, method, **params):
        self.write({"jsonrpc": "2.0", "id": 7, "method": method, "params": params})
        return json.loads(self.stream.readline())["result"]

    def write(self, message):
        self.socket.sendall(message if isinstance(message, bytes) else json.dumps(message).encode() + b"\n")

    def call(self, name="fix", **arguments):
        answer = self.ask("tools/call", name=name, arguments=arguments)
        return answer["content"][0]["text"], answer["isError"]

    def closed(self):
        try:
            return self.stream.readline() == b""
        except ConnectionError:
            return True


@pytest.fixture
def serve(tmp_path):
    """Start a server for the function *fix*; return it with a way to connect."""
    servers, clients = [], []

    def start(fix=lambda arguments: "ok", max_calls=5):
        path = str(tmp_path / "s")
        server = ToolServer(path, [AgentTool("fix", "Bring the link up", SCHEMA, fix)], max_calls)
        servers.append(server)

        def connect():
            clients.append(Client(path))
            return clients[-1]

        return server, connect

    yield start
    for client in clients:
        client.stream.close()
        client.socket.close()
    for server in servers:
        server.refuse()


def raising(error):
    def fix(_arguments):
        raise error
    return fix


def test_the_agent_sees_the_tools_and_gets_the_answer(serve):
    server, connect = serve(lambda arguments: f"port {arguments['port']} is up")
    client = connect()
    assert client.ask("initialize", protocolVersion="2025-06-18") == {
        "protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "board", "version": "1"},
    }
    client.write({"jsonrpc": "2.0", "method": "notifications/initialized"})  # no id, so no answer
    assert client.ask("tools/list") == {"tools": [{"name": "fix", "description": "Bring the link up", "inputSchema": SCHEMA}]}
    assert client.ask("resources/list") == {}
    assert client.call(port=2) == ("port 2 is up", False)
    (entry,) = server.log
    assert entry.pop("at") >= 0 and entry.pop("seconds") >= 0
    assert entry == {"tool": "fix", "arguments": {"port": 2}, "ok": True, "output_chars": 12}


def test_a_long_answer_is_cut(serve):
    server, connect = serve(lambda _: "x" * (MAX_TEXT + 1))
    assert connect().call() == ("x" * MAX_TEXT, False)
    assert server.log[0]["output_chars"] == MAX_TEXT + 1


def test_the_number_of_calls_is_exact(serve):
    calls = []
    server, connect = serve(lambda arguments: calls.append(arguments) or "ok", max_calls=2)
    client = connect()
    assert client.call("shell") == ("no such tool: shell", True)  # nothing ran, so it does not count
    assert [client.call(), client.call(), client.call()] == [("ok", False), ("ok", False), ("no tool call left", True)]
    assert (len(calls), server.stop_reason) == (2, "tool_budget")
    assert client.call() == ("the take-over has ended", True)


@pytest.mark.parametrize("error, stop_reason", [(StopTakeover(), "done"), (StopTakeover("console_busy"), "console_busy")])
def test_a_tool_ends_the_take_over(serve, error, stop_reason):
    server, connect = serve(raising(error))
    client = connect()
    assert client.call() == ("", False)
    assert (server.stop_reason, server.unknown) == (stop_reason, "")
    assert client.call() == ("the take-over has ended", True)


def test_a_broken_tool_names_only_the_type_of_the_error(serve):
    server, connect = serve(raising(RuntimeError("password is hunter2")))
    assert connect().call() == ("tool failed: RuntimeError", True)
    assert (server.stop_reason, server.unknown, server.log[0]["ok"]) == ("", "", False)


class LinkLost(RuntimeError):
    def __init__(self, text):
        super().__init__(text)
        self.transport_result = {"outcome": "unknown"}


@pytest.mark.parametrize("error, unknown", [
    (OutcomeUnknown("no answer after reboot"), "no answer after reboot"),
    (OutcomeUnknown(), "an agent command"),
    (LinkLost("sent, no answer"), "LinkLost"),  # what a transport helper raises, as in execute_step
])
def test_a_command_with_unknown_outcome_ends_the_take_over(serve, error, unknown):
    server, connect = serve(raising(error))
    client = connect()
    assert client.call()[1] is True
    assert (server.stop_reason, server.unknown) == ("outcome_unknown", unknown)
    assert client.call() == ("the take-over has ended", True)


@pytest.mark.parametrize("returned", [
    {"success": False, "outcome": "unknown"}, {"success": False, "transport_result": {"partial": True}},
])
def test_an_unknown_outcome_may_be_said_as_in_execute_step(serve, returned):
    """Turned into text, it would be a good call, and the next verify_env could end in a Pass."""
    server, connect = serve(lambda _arguments: returned)
    assert connect().call()[1] is True
    assert (server.stop_reason, server.unknown, server.log[0]["ok"]) == ("outcome_unknown", "an agent command", False)


@pytest.mark.parametrize("returned", ["", "outcome: unknown", None, False, {"success": False, "outcome": "completed"}])
def test_any_other_answer_is_only_text_for_the_agent(serve, returned):
    server, connect = serve(lambda _arguments: returned)
    assert connect().call() == (str(returned), False)
    assert server.stop_reason == ""


def test_open_connection_is_dead_after_refuse(serve):
    calls = []
    server, connect = serve(calls.append)
    client = connect()
    client.call()
    server.refuse()
    assert client.closed()
    with pytest.raises(OSError):
        connect()
    assert len(calls) == 1


def test_a_call_that_waits_for_its_turn_is_refused_after_the_end(serve):
    started, release, calls = threading.Event(), threading.Event(), []

    def fix(arguments):
        calls.append(arguments["port"])
        started.set()
        release.wait(5)
        return "ok"

    server, connect = serve(fix)
    connect().write({"id": 1, "method": "tools/call", "params": {"name": "fix", "arguments": {"port": 1}}})
    started.wait(5)
    waiting = threading.Thread(target=server._call, args=("fix", {"port": 2}))
    waiting.start()
    server.refuse()
    assert server.wait(0) is False  # the first call is still running
    release.set()
    waiting.join(5)
    assert server.wait(5) is True
    assert calls == [1]


@pytest.mark.parametrize("line", [
    b"5\n", b"null\n", b"no json\n", b"[" * 100_000 + b"\n", b'{"id":1,"method":"tools/call","params":[1]}\n',
    b'{"id":1,"method":"initialize"}\n', b"x" * 1_100_000,
], ids=["number", "null", "text", "deep", "params", "no version", "endless line"])
def test_a_message_that_is_no_request_closes_the_connection(serve, line, capfd):
    _, connect = serve()
    client = connect()
    try:
        client.write(line)
    except ConnectionError:
        pass
    assert client.closed()
    assert connect().call() == ("ok", False)  # the others go on
    assert capfd.readouterr().err == ""


@pytest.mark.parametrize("arguments", [[1, 2], "x", 5])
def test_only_an_object_reaches_the_tool_as_arguments(serve, arguments):
    calls = []
    server, connect = serve(calls.append)
    answer = connect().ask("tools/call", name="fix", arguments=arguments)
    assert answer == {"content": [{"type": "text", "text": "arguments must be an object"}], "isError": True}
    assert calls == server.log == []


def test_nothing_is_kept_of_a_client_that_left(serve):
    server, connect = serve()
    threads = threading.active_count()
    for _ in range(3):
        client = connect()
        client.call()
        client.stream.close()
        client.socket.close()
    for thread in threading.enumerate()[threads:]:
        thread.join(5)
    assert server._clients == set()


def test_a_secret_argument_reaches_the_tool_but_not_the_record(tmp_path):
    seen = []
    schema = {"type": "object", "properties": {
        "ssid": {"type": "string"},
        "key": {"type": "string", "writeOnly": True},
        "users": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "pin": {"writeOnly": True},
        }}},
        "many": {"items": True},
        "any": True,
    }}
    sent = {"ssid": "lab", "key": "s3cret", "users": [{"name": "a", "pin": 7}], "many": [1], "any": [1], "kee": "s3cret"}
    server = ToolServer(str(tmp_path / "t.sock"), [AgentTool("join", "", schema, lambda a: seen.append(a) or "ok")], 5)
    try:
        assert server._call("join", sent) == ("ok", True)
    finally:
        server.refuse()
    assert seen == [sent]
    assert server.log[0]["arguments"] == {
        "ssid": "lab", "key": "<hidden>", "users": [{"name": "a", "pin": "<hidden>"}], "many": [1], "any": "<hidden>",
        "kee": "<hidden>",
    }


@pytest.mark.parametrize("schema", [{"type": "object"}, {}, {"properties": None}])
def test_a_tool_that_declares_no_argument_has_all_of_them_hidden(tmp_path, schema):
    server = ToolServer(str(tmp_path / "t.sock"), [AgentTool("join", "", schema, lambda a: a["key"])], 5)
    try:
        assert server._call("join", {"key": "s3cret"}) == ("s3cret", True)
    finally:
        server.refuse()
    assert server.log[0]["arguments"] == {"key": "<hidden>"}


LOGIN = {"type": "object", "properties": {"user": {"type": "string"}, "pin": {"type": "string", "writeOnly": True}}}


@pytest.mark.parametrize("schema, sent, kept", [
    (LOGIN, '{"pin": "s3cret"}', "<hidden>"),
    (LOGIN, ["a", "s3cret"], "<hidden>"),
    ({"type": "array", "items": {"writeOnly": True}}, "s3cret", "<hidden>"),
    ({"type": "array", "items": {"writeOnly": True}}, {"pin": "s3cret"}, {"pin": "<hidden>"}),
    ({"type": "array"}, [{"pin": "s3cret"}], "<hidden>"),
    (True, {"a": [{"pin": "s3cret"}]}, {"a": "<hidden>"}),
])
def test_an_argument_in_another_shape_than_declared_does_not_show_what_is_hidden(tmp_path, schema, sent, kept):
    tool = AgentTool("join", "", {"properties": {"login": schema}}, lambda _: "ok")
    server = ToolServer(str(tmp_path / "t.sock"), [tool], 5)
    try:
        server._call("join", {"login": sent})
    finally:
        server.refuse()
    assert server.log[0]["arguments"] == {"login": kept}
