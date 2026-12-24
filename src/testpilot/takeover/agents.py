"""The supported CLIs: which one the operator enabled, and its exact command line in the sandbox."""

from __future__ import annotations

import base64
from collections.abc import Iterator, Sequence
from datetime import datetime
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time
from typing import Any

import yaml

from testpilot.takeover.sandbox import HOME, Refused
from testpilot.takeover.session import Launch, TakeoverRequest, TakeoverResult, run_session
from testpilot.takeover.tools import AgentTool, StopTakeover

SHIPPED = Path(__file__).with_name("agents.yaml")
MARGIN_SECONDS = 300
_RELAY = {"command": "/usr/bin/python3", "args": ["-I", "/agent/inside.py", "relay", "/agent/io/tool.sock"]}
_CODEX_OFF = (
    "shell_tool unified_exec apps plugins remote_plugin hooks goals image_generation view_image multi_agent browser_use "
    "browser_use_external browser_use_full_cdp_access computer_use in_app_browser tool_suggest "
    "skill_mcp_dependency_install workspace_dependencies shell_snapshot sleep_tool memories daemon_auto_start "
    "daemon_updates model_catalog_lookup request_permissions_tool"
).split()

# An entry that names no tool removes nothing, so the init event is checked too.
_GROK_OFF = (
    "run_terminal_cmd,read_file,grep,list_dir,search_replace,write,hashline_read,hashline_grep,hashline_edit,todo_write,"
    "web_search,web_fetch,Agent,task,kill_task,get_task_output,wait_tasks,send_subagent_message,lsp,monitor,workflow,"
    "image_gen,image_edit,image_to_video,enter_plan_mode,exit_plan_mode,ask_user_question,update_goal,send_feedback,"
    "scheduler_create,scheduler_delete,scheduler_list"
)
# "tools: []" and excludeDefaultComponents leave out every built-in tool.
_AGY_AGENT = """---
name: board
description: Repairs the test environment
mainAgent: true
tools: []
excludeDefaultComponents: true
inheritCustomizations: false
inheritMcp: true
---
Repair the test environment with the tools you are given.
"""


class AgentSettingsError(ValueError):
    """The operator's agents.yaml cannot be used."""


def settings_path() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "testpilot" / "agents.yaml"


def enabled_agent(cli: str | None = None) -> Agent | None:
    """The CLI the operator switched on with ``use: <cli>``; None, the default, means no take-over.

    With *cli* it is that one, enabled or not. The operator's changes to its settings count in both cases.
    """
    try:
        own = yaml.safe_load(settings_path().read_text(encoding="utf-8")) or {}
    except (FileNotFoundError, NotADirectoryError):
        own = {}
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise AgentSettingsError(f"agents.yaml cannot be read: {type(exc).__name__}") from exc
    if not isinstance(own, dict):
        raise AgentSettingsError(f"agents.yaml must be a mapping, got {type(own).__name__}")
    use = own.pop("use", None)
    if not isinstance(use, str | None):
        raise AgentSettingsError(f"agents.yaml: use must name one CLI, got {type(use).__name__}")
    cli = cli or use
    return None if cli is None else Agent(cli, own)


class Agent:
    """One CLI with the shipped settings and the operator's changes to them."""

    def __init__(self, cli: str, own: dict[str, Any] | None = None) -> None:
        shipped = yaml.safe_load(SHIPPED.read_text(encoding="utf-8"))
        own = own or {}
        unknown = sorted({str(name) for name in (cli, *own) if name not in shipped})
        if unknown:
            raise AgentSettingsError(f"agents.yaml: unsupported CLI {', '.join(unknown)}; supported: {', '.join(shipped)}")
        changes = own.get(cli) or {}
        if not isinstance(changes, dict):
            raise AgentSettingsError(f"agents.yaml: {cli} must be a mapping, got {type(changes).__name__}")
        for name, value in changes.items():
            if name in shipped[cli] and type(value) is not type(shipped[cli][name]):
                raise AgentSettingsError(f"agents.yaml: {cli} {name} must be a {type(shipped[cli][name]).__name__}")
        wrong = sorted(set(changes) - set(shipped[cli]))
        if wrong:
            raise AgentSettingsError(f"agents.yaml: {cli} has no setting {', '.join(wrong)}")
        self.cli = cli
        self.settings = {**shipped[cli], **changes}

    def launch(self, tools: Sequence[str], seconds: float, *, qualified_only: bool = True) -> Launch:
        """Build the command line, or refuse. Nothing has been started for the agent yet."""
        settings = self.settings
        found = _find(self.cli)
        if found is None:
            raise Refused(f"{self.cli} is not installed")
        version = _version(found)
        exact = f"{version} {settings['model']} {settings['effort']}"
        if qualified_only and exact not in settings["qualified"]:
            raise Refused(f"not qualified: {self.cli} {exact}; run 'testpilot agent-check {self.cli}'")
        credential = Path.home() / settings["credential"]
        _check_credential(credential, settings["expires"], seconds + MARGIN_SECONDS)
        parts = _ADAPTERS[self.cli](Path(found).resolve(), settings, tools)
        target = f"{HOME}/{settings['credential']}"
        # These two files also hold logins of other services; hand over the one entry the CLI needs.
        entry = {"claude": "claudeAiOauth", "pi": settings["model"].partition("/")[0]}.get(self.cli)
        if entry is None:
            parts["read_only"].append((str(credential), target))
        else:
            try:
                login = json.loads(credential.read_text(encoding="utf-8"))[entry]
            except KeyError:
                raise Refused(f"no login for {entry} in ~/{settings['credential']}") from None
            parts["files"] = {**parts.get("files", {}), target: json.dumps({entry: login})}
        return Launch(
            cli=self.cli, version=version, model=settings["model"], effort=settings["effort"],
            reports=settings["reports"], hosts=tuple(settings["hosts"]), **parts,
        )


def check(cli: str, audit_file: Path) -> tuple[TakeoverResult, bool]:
    """Let the CLI call one harmless tool in the real sandbox, with the operator's login."""
    agent = enabled_agent(cli)
    code, seen = secrets.token_hex(4), []

    def confirm(arguments: dict[str, Any]) -> str:
        seen.append(arguments.get("code"))
        raise StopTakeover

    request = TakeoverRequest(
        goal=f"Call the tool confirm once with code {code}. Do nothing else.",
        tools=[AgentTool("confirm", "Confirm a code", {
            "type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"],
        }, confirm)],
        seconds=300, max_tool_calls=3,
    )
    result = run_session(request, agent, audit_file, qualified_only=False)
    return result, result.completed and seen == [code]


def _find(cli: str) -> str | None:
    """The first on PATH that can run alone, else the first: the operator's wrapper may lie before the program."""
    found = [program for folder in os.get_exec_path() if (program := shutil.which(cli, path=folder))]
    for program in found:
        path = Path(program).resolve()
        if _is_elf(path) or (path.parent / _COPILOT_PROGRAM).is_file():
            return program
    return found[0] if found else None


def _is_elf(path: Path) -> bool:
    with path.open("rb") as stream:
        return stream.read(4) == b"\x7fELF"


def _version(program: str) -> str:
    done = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    match = re.search(r"\d+\.\d+\.\d+", done.stdout)
    if match is None:
        raise Refused(f"cannot read the version of {Path(program).name}")
    return match.group()


def _check_credential(path: Path, field: str, seconds: float) -> None:
    """No CLI can keep a renewed login in the sandbox, so one that ends too early must stop the start."""
    if not path.is_file():
        raise Refused(f"no login found: ~/{path.relative_to(Path.home())}")
    if not field:
        return
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        for key in field.split("."):
            if value.get("type") == "api_key":  # pi; such a key has no end
                return
            value = value[key]
        if isinstance(value, str) and value[:1].isdigit():
            value = datetime.fromisoformat(value).timestamp()
        elif isinstance(value, str):  # a JSON web token; its expiry is in the middle part
            middle = value.split(".")[1]
            value = json.loads(base64.urlsafe_b64decode(middle + "=" * (-len(middle) % 4)))["exp"]
        ends = value / 1000 if value > 1e12 else value
    except Exception as exc:
        raise Refused(f"cannot read when the login ends: {type(exc).__name__}") from None
    if ends < time.time() + seconds:
        raise Refused("the login ends before the time limit; log in again")


def _program(path: Path, target: str) -> tuple[str, str]:
    if not _is_elf(path):
        raise Refused(f"{path.name} is not a standalone program")
    return str(path), target


def _events(output: bytes) -> Iterator[dict[str, Any]]:
    for line in output.splitlines():
        if line.startswith(b"{"):
            yield json.loads(line)


def _claude(path: Path, settings: dict[str, Any], tools: Sequence[str]) -> dict[str, Any]:
    names = [f"mcp__board__{tool}" for tool in tools]

    def report(output: bytes) -> dict[str, Any]:
        said: dict[str, Any] = {}
        for event in _events(output):
            if event.get("subtype") == "init":
                said["reported_model"] = event["model"]
                said["other_tools"] = sorted(set(event["tools"]) - {*names, "DeferredToolPlaceholder"})
            elif event.get("type") == "result":
                said["usage"] = event["modelUsage"]
        return said

    return {
        "argv": [
            "/opt/agent/claude", "-p", "--model", settings["model"], "--effort", settings["effort"], "--tools", "",
            "--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": {"board": {"type": "stdio", **_RELAY}}}),
            "--allowedTools", ",".join(names), "--setting-sources", "", "--disable-slash-commands", "--no-chrome",
            "--no-session-persistence", "--permission-mode", "dontAsk", "--output-format", "stream-json", "--verbose",
            "--", "{goal}",
        ],
        "read_only": [_program(path, "/opt/agent/claude")],
        "env": {"DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"},
        "report": report,
    }


def _codex(path: Path, settings: dict[str, Any], tools: Sequence[str]) -> dict[str, Any]:
    _program(path, "")
    release = path.parent.parent
    if not (release / "codex-package.json").is_file():
        raise Refused("the codex release folder was not found")
    done = subprocess.run([str(path), "debug", "models"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    try:
        catalog = json.loads(done.stdout)
        for model in catalog["models"]:
            model.update(apply_patch_tool_type=None, experimental_supported_tools=[], shell_type="disabled", tool_mode="direct")
    except (ValueError, KeyError, TypeError) as exc:
        raise Refused(f"cannot read the model list of codex: {type(exc).__name__}") from None
    server = f'{{command="{_RELAY["command"]}",args={json.dumps(_RELAY["args"])},default_tools_approval_mode="approve"}}'

    def report(output: bytes) -> dict[str, Any]:
        return {"usage": event["usage"] for event in _events(output) if event.get("type") == "turn.completed"}

    return {
        "argv": [
            "/opt/agent/bin/codex", "exec", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check", "--json",
            "--color", "never", "-C", "/work", "-m", settings["model"], "--effort", settings["effort"], "-s", "read-only",
            "-c", 'approval_policy="never"', "--web-search", "disabled", "--no-subagents",
            *(word for name in _CODEX_OFF for word in ("--disable", name)),
            "-c", "skills.bundled.enabled=false", "-c", 'model_catalog_json="/opt/models.json"',
            "-c", f"mcp_servers.board={server}", "{goal}",
        ],
        "read_only": [(str(release), "/opt/agent")],
        "files": {"/opt/models.json": json.dumps(catalog)},
        "report": report,
    }


_COPILOT_PROGRAM = "node_modules/@github/copilot-linux-x64/copilot"  # beside the script that npm installs


def _copilot(path: Path, settings: dict[str, Any], tools: Sequence[str]) -> dict[str, Any]:
    inner = path.parent / _COPILOT_PROGRAM

    def report(output: bytes) -> dict[str, Any]:
        said: dict[str, Any] = {}
        for event in _events(output):
            if event.get("type") == "session.start":
                said["reported_model"] = event["data"]["selectedModel"]
            elif event.get("type") == "result":
                said["usage"] = event["usage"]
        return said

    return {
        "argv": [
            "/opt/agent/copilot", "--no-auto-update", "--no-color", "--output-format", "json", "--log-level", "error",
            "--model", settings["model"], "--reasoning-effort", settings["effort"], "--no-ask-user",
            "--no-custom-instructions", "--disable-builtin-mcps", "--disallow-temp-dir", "--disable-client-telemetry",
            "--sync-session=off", "--additional-mcp-config",
            json.dumps({"mcpServers": {"board": {"type": "stdio", **_RELAY, "tools": ["*"]}}}),
            "--available-tools", *(f"board-{tool}" for tool in tools), "--allow-tool", "board", "-p", "{goal}",
        ],
        "read_only": [_program(inner if inner.is_file() else path, "/opt/agent/copilot")],
        "env": {"COPILOT_AUTO_UPDATE": "false"},
        "report": report,
    }


def _pi(path: Path, settings: dict[str, Any], tools: Sequence[str]) -> dict[str, Any]:
    script = "node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js"
    managed = path.parent.parent / "install"  # pi's own installer: a launcher script beside its releases
    folders = [*path.parents]
    if (managed / "current-version").is_file():
        folders.append(managed / "releases" / (managed / "current-version").read_text(encoding="utf-8").strip())
    release = next((folder for folder in folders if (folder / script).is_file()), None)
    node = shutil.which("node")
    if release is None or node is None:
        raise Refused("the pi release folder or node was not found")

    def report(output: bytes) -> dict[str, Any]:
        said: dict[str, Any] = {}
        for event in _events(output):
            message = event.get("message") or {}
            if event.get("type") == "message_end" and message.get("role") == "assistant":
                said.update(reported_model=message["model"], reported_effort=message.get("thinkingLevel", ""), usage=message["usage"])
        return said

    return {
        "argv": [
            "/opt/node", f"/opt/agent/{script}", "--offline", "--no-session", "--mode", "json",
            "--model", settings["model"], "--thinking", settings["effort"], "--no-approve", "--no-context-files",
            "--no-skills", "--no-prompt-templates", "--no-themes", "--no-extensions", "-e", "builtin:mcp",
            "--tools", ",".join(f"mcp__board__{tool}" for tool in tools), "-p", "{goal}",
        ],
        "read_only": [(str(release / "node_modules"), "/opt/agent/node_modules"), _program(Path(node).resolve(), "/opt/node")],
        "files": {f"{HOME}/.pi/agent/mcp.json": json.dumps({"mcpServers": {"board": {**_RELAY, "exposure": "direct"}}})},
        "env": {"PI_OFFLINE": "1", "PI_TELEMETRY": "0"},
        "report": report,
    }


def _gemini(path: Path, settings: dict[str, Any], tools: Sequence[str]) -> dict[str, Any]:
    package = path.parent.parent  # <package>/bundle/gemini.js
    node = shutil.which("node")
    if package.name != "gemini-cli" or node is None:
        raise Refused("the gemini-cli package folder or node was not found")
    own = {
        "security": {"auth": {"selectedType": "oauth-personal"}},
        "general": {"enableAutoUpdate": False},
        "privacy": {"usageStatisticsEnabled": False},
        "skills": {"enabled": False},
        "hooksConfig": {"enabled": False},
        "tools": {"core": [f"mcp_board_{tool}" for tool in tools]},  # an allowlist, for built-in tools too
        "mcpServers": {"board": {**_RELAY, "trust": True}},
    }

    def report(output: bytes) -> dict[str, Any]:
        said: dict[str, Any] = {}
        for event in _events(output):
            if event.get("type") == "init":
                said["reported_model"] = event["model"]
            elif event.get("type") == "result":
                said["usage"] = event["stats"]
        return said

    return {
        "argv": [
            "/opt/node", "/opt/agent/bundle/gemini.js", "--model", settings["model"], "--output-format", "stream-json",
            "--skip-trust", "--extensions", "none", "--allowed-mcp-server-names", "board", "-p", "{goal}",
        ],
        "read_only": [(str(package), "/opt/agent"), _program(Path(node).resolve(), "/opt/node")],
        "files": {f"{HOME}/.gemini/settings.json": json.dumps(own)},
        "env": {"NODE_USE_ENV_PROXY": "1", "GEMINI_CLI_NO_RELAUNCH": "true"},
        "report": report,
    }


def _grok(path: Path, settings: dict[str, Any], tools: Sequence[str]) -> dict[str, Any]:
    names = [f"board__{tool}" for tool in tools]

    def report(output: bytes) -> dict[str, Any]:
        said: dict[str, Any] = {}
        for event in _events(output):
            if event.get("subtype") == "init":
                said["reported_model"] = event["model"]
                # The model reaches the plugin's tools through the first two.
                said["other_tools"] = sorted(set(event["tools"]) - {"search_tool", "use_tool", *names})
            elif event.get("type") == "result":
                said["usage"] = event["modelUsage"]
        return said

    server = f"[mcp_servers.board]\ncommand = {json.dumps(_RELAY['command'])}\nargs = {json.dumps(_RELAY['args'])}\n"
    return {
        "argv": [
            "/opt/agent/grok", "--model", settings["model"], "--reasoning-effort", settings["effort"],
            "--output-format", "streaming-messages-json", "--disallowed-tools", _GROK_OFF,
            "--disable-web-search", "--no-subagents", "--no-plan", "--permission-mode", "dontAsk",
            "--allow", "MCPTool(board__*)", "--deny", "Read",  # use_tool can take its arguments from a file
            "-p", "{goal}",
        ],
        "read_only": [_program(path, "/opt/agent/grok")],
        "files": {f"{HOME}/.grok/config.toml": server},
        "env": {"GROK_DISABLE_AUTOUPDATER": "1", "GROK_MEMORY": "0", "GROK_TELEMETRY_ENABLED": "0"},
        "report": report,
    }


def _agy(path: Path, settings: dict[str, Any], tools: Sequence[str]) -> dict[str, Any]:
    names = [f"mcp_board_{tool}" for tool in tools]
    server = {**_RELAY, "tools": {tool: {"eager": True} for tool in tools}}  # offered directly, not on demand
    session = {"permissions": {"allow": [f"mcp(board/{tool})" for tool in tools]}, "trustedWorkspaces": ["/work"]}

    def report(output: bytes) -> dict[str, Any]:
        said: dict[str, Any] = {}
        for event in _events(output):
            if event.get("event") == "init":
                said["reported_model"] = event["init"]["model"]
                said["other_tools"] = sorted(set(event["init"]["tools"]) - {*names})
            elif event.get("event") == "result":
                said["usage"] = event["result"]["usage"]
        return said

    return {
        "argv": [
            "/opt/agent/agy", "--model", settings["model"], "--effort", settings["effort"], "--agent", "board",
            "--output-format", "stream-json", "--no-server", "--disable-slash-commands",
            "--settings", json.dumps(session), "-p", "{goal}",
        ],
        "read_only": [_program(path, "/opt/agent/agy")],
        "files": {
            "/work/.agents/agents/board/agent.md": _AGY_AGENT,
            f"{HOME}/.gemini/config/mcp_config.json": json.dumps({"mcpServers": {"board": server}}),
        },
        "report": report,
    }


_ADAPTERS = {
    "claude": _claude, "codex": _codex, "copilot": _copilot, "pi": _pi, "gemini": _gemini, "grok": _grok, "agy": _agy,
}
