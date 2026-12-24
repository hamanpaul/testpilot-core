"""Serve the plugin's tools to the agent. Core owns the socket, the count and the log."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import contextlib
from dataclasses import dataclass
import json
import socket
import threading
import time
from typing import Any

from testpilot.core.cleanup_result import has_unknown_transport_outcome, project_transport_evidence
from testpilot.core.results import OutcomeUnknown, declared_evidence

MAX_TEXT = 65_536
MAX_LINE = 1_000_000


class StopTakeover(Exception):
    """Raise from a tool to end the take-over: "done" when ready to verify, any other word to give up."""


@dataclass(frozen=True)
class AgentTool:
    """One function the agent may call. It runs outside the sandbox, in the plugin's own code.

    The schema only tells the model what to send: *call* must check every argument itself.
    An argument marked ``"writeOnly": true`` directly in ``properties`` or ``items`` is hidden in the record.
    """

    name: str
    description: str
    input_schema: dict[str, Any]
    call: Callable[[dict[str, Any]], str]


def _shown(value: Any, schema: Any) -> Any:
    """*value* for the record. Hidden: what *schema* marks ``writeOnly``, and what it does not declare."""
    schema = schema if isinstance(schema, dict) else {}
    if schema.get("writeOnly") is True:
        return "<hidden>"
    declared = schema.get("properties") or {}
    if isinstance(value, dict):
        return {key: _shown(item, declared[key]) if key in declared else "<hidden>" for key, item in value.items()}
    if isinstance(value, list) and "items" in schema:
        return [_shown(item, schema["items"]) for item in value]
    # Going down only as far as the schema does: the agent decides how deep *value* is.
    return "<hidden>" if isinstance(value, list) or declared or "items" in schema else value


class ToolServer:
    """A minimal MCP server (JSON-RPC lines) on a private unix socket. One call at a time."""

    def __init__(self, path: str, tools: Sequence[AgentTool], max_calls: int) -> None:
        self.log: list[dict[str, Any]] = []
        self.stop_reason = ""
        self.unknown = ""
        self._tools = {tool.name: tool for tool in tools}
        self._max_calls = max_calls
        self._started = time.monotonic()
        self._turn = threading.Lock()
        self._closed = False
        self._clients: set[socket.socket] = set()
        self._server = socket.socket(socket.AF_UNIX)
        self._server.bind(path)
        self._server.listen(4)
        threading.Thread(target=self._accept, daemon=True).start()

    def refuse(self) -> None:
        """Take the entry back: no further call is accepted, on open connections either."""
        self._closed = True
        for item in (self._server, *self._clients):
            # close() alone leaves the listener reachable while a thread waits in accept().
            with contextlib.suppress(OSError):
                item.shutdown(socket.SHUT_RDWR)
            item.close()

    def wait(self, seconds: float) -> bool:
        """True once the call in flight, if any, has returned. Keeps the turn, so none can follow."""
        return self._turn.acquire(timeout=seconds)

    def _accept(self) -> None:
        with contextlib.suppress(OSError):
            while True:
                client, _ = self._server.accept()
                self._clients.add(client)
                threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        """Answer line by line; a line that is too long or no request ends the connection."""
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            with client, client.makefile("rb") as stream:
                while (line := stream.readline(MAX_LINE)).endswith(b"\n"):
                    message = json.loads(line)
                    if "id" not in message:
                        continue
                    answer = {"jsonrpc": "2.0", "id": message["id"], "result": self._answer(message)}
                    client.sendall(json.dumps(answer).encode() + b"\n")
        self._clients.discard(client)

    def _answer(self, message: dict[str, Any]) -> dict[str, Any]:
        method, params = message.get("method"), message.get("params") or {}
        if method == "initialize":
            return {
                "protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                "serverInfo": {"name": "board", "version": "1"},
            }
        if method == "tools/list":
            return {"tools": [
                {"name": t.name, "description": t.description, "inputSchema": t.input_schema}
                for t in self._tools.values()
            ]}
        if method == "tools/call":
            text, ok = self._call(str(params.get("name")), params.get("arguments") or {})
            return {"content": [{"type": "text", "text": text[:MAX_TEXT]}], "isError": not ok}
        return {}

    def _call(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        with self._turn:
            if self._closed or self.stop_reason:
                return "the take-over has ended", False
            if type(arguments) is not dict:
                return "arguments must be an object", False
            if name not in self._tools:
                return f"no such tool: {name[:80]}", False
            if len(self.log) >= self._max_calls:
                self.stop_reason = "tool_budget"
                return "no tool call left", False
            begin, ok, text = time.monotonic(), False, ""
            entry: dict[str, Any] = {
                "at": round(begin - self._started, 3), "tool": name,
                "arguments": _shown(arguments, self._tools[name].input_schema),
            }
            self.log.append(entry)
            try:
                returned = self._tools[name].call(arguments)
                if has_unknown_transport_outcome(declared_evidence(returned)):  # said as execute_step says it
                    raise OutcomeUnknown
                text, ok = str(returned), True
            except StopTakeover as exc:
                self.stop_reason, ok = str(exc) or "done", True
            except OutcomeUnknown as exc:
                self.stop_reason, self.unknown = "outcome_unknown", str(exc) or "an agent command"
            except Exception as exc:
                if has_unknown_transport_outcome(project_transport_evidence(exc)):
                    self.stop_reason, self.unknown = "outcome_unknown", type(exc).__name__
                text = f"tool failed: {type(exc).__name__}"
            entry.update(ok=ok, seconds=round(time.monotonic() - begin, 3), output_chars=len(text))
            return text, ok
