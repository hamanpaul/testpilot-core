"""The operator's choice, the checks before a start, and the command line of every CLI.

No real CLI and no real login: each test has a home, a PATH and stand-in programs of its own.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import tempfile
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from testpilot.takeover import (
    AgentTool,
    StopTakeover,
    TakeoverRequest,
    TakeoverResult,
    agents,
    run_session,
)
from testpilot.takeover.agents import Agent, AgentSettingsError, enabled_agent
from testpilot.takeover.sandbox import HOME, Refused
from tests.fixtures import fake_agent

CLIS = ("claude", "codex", "copilot", "pi", "gemini", "grok", "agy")
PROGRAM = Path(sys.executable).resolve()  # a real ELF program that every machine with these tests has
VERSION = ".".join(map(str, sys.version_info[:3]))
RELAY = ["-I", "/agent/inside.py", "relay", "/agent/io/tool.sock"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    (folder / "bin").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(folder / ".config"))
    monkeypatch.setenv("PATH", str(folder / "bin"))
    return folder


def write(path, content=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    return path


def link(path, program=PROGRAM):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(program)
    return path


def script(path, body):
    write(path, f"#!/bin/sh\n{body}\n").chmod(0o755)
    return path


def config(home, text):
    return write(home / ".config/testpilot/agents.yaml", text)


def token(ends):
    middle = base64.urlsafe_b64encode(json.dumps({"exp": ends}).encode()).decode().rstrip("=")
    return f"eyJh.{middle}.c2ln"


# --- agents.yaml of the operator ---


@pytest.mark.parametrize("text", [None, "", "claude: {model: x}\n"])
def test_no_cli_is_the_default(home, text):
    if text is not None:
        config(home, text)
    assert enabled_agent() is None


def test_the_operator_changes_single_settings(home):
    config(home, 'use: claude\nclaude: {qualified: ["9.8.7 fable max"]}\n')
    agent = enabled_agent()
    assert (agent.cli, agent.settings["qualified"]) == ("claude", ["9.8.7 fable max"])
    assert {**agent.settings, "qualified": []} == Agent("claude").settings


def test_the_settings_lie_in_the_home_folder_without_xdg(home, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert agents.settings_path() == home / ".config/testpilot/agents.yaml"


def test_a_config_folder_that_is_no_folder_means_no_cli(home, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "/dev/null")
    assert enabled_agent() is None


@pytest.mark.parametrize("text, said", [
    ("[1]", "agents.yaml must be a mapping, got list"),
    ("a: [", "agents.yaml cannot be read: ParserError"),
    ("use: cursor", f"agents.yaml: unsupported CLI cursor; supported: {', '.join(CLIS)}"),
    ("use: claude\ncursor: {}\n5: {}", "agents.yaml: unsupported CLI 5, cursor; supported: "),
    ("use: claude\nclaude: {modle: x}", "agents.yaml: claude has no setting modle"),
    ("use: [claude]", "agents.yaml: use must name one CLI, got list"),
    ("use: claude\nclaude: 5", "agents.yaml: claude must be a mapping, got int"),
    ("use: claude\nclaude: [model]", "agents.yaml: claude must be a mapping, got list"),
    ("use: claude\nclaude: {hosts: api.anthropic.com}", "agents.yaml: claude hosts must be a list"),
    ("use: claude\nclaude: {qualified: 2.1.3 fable max}", "agents.yaml: claude qualified must be a list"),
])
def test_settings_that_cannot_be_used_are_named(home, text, said):
    config(home, text)
    with pytest.raises(AgentSettingsError) as error:
        enabled_agent()
    assert str(error.value).startswith(said)


def test_no_shipped_cli_is_qualified():
    """Only the operator's own agent-check can say that a version is good."""
    shipped = yaml.safe_load(agents.SHIPPED.read_text())
    assert tuple(shipped) == CLIS
    assert [entry["qualified"] for entry in shipped.values()] == [[]] * len(CLIS)


@pytest.mark.parametrize("cli, host", [
    ("gemini", "oauth2.googleapis.com"),  # asked at every start whether the login is valid; 403 means logged out
    ("agy", "daily-cloudcode-pa.googleapis.com"),  # the only host in its own logs for requests to the model
])
def test_the_host_that_a_cli_cannot_do_without_is_listed(cli, host):
    assert host in Agent(cli).settings["hosts"]


# --- the checks before a start ---


def claude(home, **login):
    """An enabled, installed and qualified claude; *login* is its entry in the login file."""
    link(home / "bin/claude")
    write(home / ".claude/.credentials.json", {"claudeAiOauth": login} if login else {})
    return Agent("claude", {"claude": {"qualified": [f"{VERSION} fable max"]}})


def refusal(agent, **options):
    with pytest.raises(Refused) as error:
        agent.launch(["fix"], 60, **options)
    return str(error.value)


def in_ms(seconds):
    return (time.time() + seconds) * 1000


def test_only_the_exact_version_model_and_effort_may_start(home):
    agent = claude(home, expiresAt=in_ms(3600))
    assert agent.launch(["fix"], 60).version == VERSION
    for wrong in ([], ["0.0.1 fable max"], [f"{VERSION} opus max"], [f"{VERSION} fable high"]):
        agent.settings["qualified"] = wrong
        assert refusal(agent) == f"not qualified: claude {VERSION} fable max; run 'testpilot agent-check claude'"
        assert agent.launch(["fix"], 60, qualified_only=False).model == "fable"  # agent-check itself


def test_the_line_that_agent_check_prints_qualifies_a_cli_without_effort(home):
    link(home / "bin/node")
    script(home / "lib/gemini-cli/bundle/gemini.js", "echo 0.42.0")
    link(home / "bin/gemini", home / "lib/gemini-cli/bundle/gemini.js")
    write(home / ".gemini/oauth_creds.json", {"expiry_date": in_ms(3600)})
    first = Agent("gemini").launch(["fix"], 60, qualified_only=False)
    printed = f"{first.version} {first.model} {first.effort}"  # as cli.agent_check does
    assert Agent("gemini", {"gemini": {"qualified": [printed]}}).launch(["fix"], 60).version == "0.42.0"


def test_a_cli_that_is_not_there_or_has_no_version_is_refused(home):
    assert refusal(Agent("claude")) == "claude is not installed"
    script(home / "bin/claude", "echo unknown")
    assert refusal(Agent("claude")) == "cannot read the version of claude"


def test_a_login_that_is_missing_or_ends_too_early_is_refused(home):
    agent = claude(home, expiresAt=in_ms(60 + agents.MARGIN_SECONDS - 10))
    assert refusal(agent) == "the login ends before the time limit; log in again"
    assert refusal(claude_with(home, {})) == "cannot read when the login ends: KeyError"
    (home / ".claude/.credentials.json").unlink()
    assert refusal(agent) == "no login found: ~/.claude/.credentials.json"


def test_an_api_key_has_no_end(home, monkeypatch):
    monkeypatch.setitem(agents._ADAPTERS, "pi", lambda *_: {"argv": [], "read_only": []})
    link(home / "bin/pi")
    write(home / ".pi/agent/auth.json", {"anthropic": {"type": "api_key", "key": "k"}})
    assert Agent("pi").launch(["fix"], 60, qualified_only=False).version == VERSION
    write(home / ".pi/agent/auth.json", {"anthropic": {"type": "oauth", "access": "k"}})
    assert refusal(Agent("pi"), qualified_only=False) == "cannot read when the login ends: KeyError"


def claude_with(home, login):
    write(home / ".claude/.credentials.json", login)
    return Agent("claude", {"claude": {"qualified": [f"{VERSION} fable max"]}})


@pytest.mark.parametrize("form", [
    lambda ends: ends, lambda ends: ends * 1000, token,
    lambda ends: datetime.fromtimestamp(ends, UTC).isoformat().replace("+00:00", "123Z"),
], ids=["seconds", "milliseconds", "web token", "time with nanoseconds"])
def test_every_way_to_write_the_end_of_a_login_is_understood(home, form):
    path = write(home / "login", {"token": {"end": form(time.time() + 1000)}})
    agents._check_credential(path, "token.end", 900)
    with pytest.raises(Refused, match="the login ends before the time limit"):
        agents._check_credential(path, "token.end", 1100)


@pytest.mark.parametrize("cli, model, login, target, kept", [
    ("claude", "fable", {"claudeAiOauth": {"expiresAt": 4e12}, "mcpOAuth": "OTHER"}, ".claude/.credentials.json",
     {"claudeAiOauth": {"expiresAt": 4e12}}),
    ("pi", "anthropic/claude-fable-5-2", {"anthropic": {"expires": 4e12}, "openai": "OTHER"}, ".pi/agent/auth.json",
     {"anthropic": {"expires": 4e12}}),
])
def test_only_the_login_that_the_cli_needs_is_handed_over(home, monkeypatch, cli, model, login, target, kept):
    monkeypatch.setitem(agents._ADAPTERS, cli, lambda *_: {"argv": [], "read_only": []})
    link(home / "bin" / cli)
    write(home / target, login)
    launch = Agent(cli, {cli: {"model": model}}).launch(["fix"], 60, qualified_only=False)
    assert {name: json.loads(text) for name, text in launch.files.items()} == {f"{HOME}/{target}": kept}
    assert launch.read_only == []


def test_a_login_file_without_the_entry_is_refused(home, monkeypatch):
    monkeypatch.setitem(agents._ADAPTERS, "pi", lambda *_: {"argv": [], "read_only": []})
    link(home / "bin/pi")
    write(home / ".pi/agent/auth.json", {"anthropic": {"expires": 4e12}})
    assert refusal(Agent("pi", {"pi": {"model": "openai/x"}}), qualified_only=False) == "no login for openai in ~/.pi/agent/auth.json"


def test_other_login_files_are_mounted_read_only(home):
    link(home / "bin/grok")
    login = write(home / ".grok/auth.json", {})
    launch = Agent("grok").launch(["fix"], 60, qualified_only=False)
    assert (str(login), f"{HOME}/.grok/auth.json") in launch.read_only


# --- one adapter per CLI ---


def adapt(cli, path, **changes):
    return agents._ADAPTERS[cli](path, {**Agent(cli).settings, **changes}, ["fix", "look"])


def after(argv, option):
    return argv[argv.index(option) + 1]


def codex_release(home, printed):
    """python in the place of codex: its first argument, "debug", is then a script in this folder."""
    write(home / "debug", f"print({json.dumps(printed)!r})" if not isinstance(printed, str) else f"print({printed!r})")
    write(home / "codex/codex-package.json")
    return link(home / "codex/bin/codex")


@pytest.fixture
def paths(home, monkeypatch):
    """Where every CLI lies when its vendor has installed it."""
    monkeypatch.chdir(home)
    link(home / "bin/node")
    write(home / "gemini-cli/bundle/gemini.js")
    write(home / "pi/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js")
    return {
        **dict.fromkeys(("claude", "copilot", "grok", "agy"), PROGRAM),
        "codex": codex_release(home, {"models": [{"slug": "x", "shell_type": "default"}]}),
        "pi": home / "pi/node_modules/.bin/pi", "gemini": home / "gemini-cli/bundle/gemini.js",
    }


@pytest.mark.parametrize("cli, program, options", [
    ("claude", ["/opt/agent/claude"], {
        "--model": "fable", "--effort": "max", "--tools": "", "--setting-sources": "", "--permission-mode": "dontAsk",
        "--allowedTools": "mcp__board__fix,mcp__board__look",
    }),
    ("codex", ["/opt/agent/bin/codex", "exec"], {"-m": "gpt-6.3-astra", "--effort": "max", "-s": "read-only", "--web-search": "disabled"}),
    ("copilot", ["/opt/agent/copilot"], {
        "--model": "claude-opus-4.8", "--reasoning-effort": "max", "--available-tools": "board-fix", "board-fix": "board-look",
        "--allow-tool": "board",
    }),
    ("pi", ["/opt/node", "/opt/agent/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js"], {
        "--model": "anthropic/claude-fable-5-2", "--thinking": "max", "--tools": "mcp__board__fix,mcp__board__look",
    }),
    ("gemini", ["/opt/node", "/opt/agent/bundle/gemini.js"], {
        "--model": "gemini-3.1-pro-preview", "--extensions": "none", "--allowed-mcp-server-names": "board",
    }),
    ("grok", ["/opt/agent/grok"], {
        "--model": "grok-4.7", "--reasoning-effort": "xhigh", "--permission-mode": "dontAsk", "--allow": "MCPTool(board__*)",
        "--deny": "Read",
    }),
    ("agy", ["/opt/agent/agy"], {"--model": "gemini-4-neon", "--effort": "xhigh", "--agent": "board"}),
])
def test_the_command_line(paths, cli, program, options):
    argv = adapt(cli, paths[cli])["argv"]
    assert argv[:len(program)] == program
    assert argv[-1] == "{goal}"
    assert {option: after(argv, option) for option in options} == options


def test_every_cli_gets_the_plugin_s_tools_through_the_one_relay(paths):
    def server(cli):
        parts = adapt(cli, paths[cli])
        files = parts.get("files", {})
        if cli == "claude":
            return json.loads(after(parts["argv"], "--mcp-config"))["mcpServers"]
        if cli == "copilot":
            return json.loads(after(parts["argv"], "--additional-mcp-config"))["mcpServers"]
        if cli == "codex":
            (setting,) = [word for word in parts["argv"] if word.startswith("mcp_servers.")]
            return tomllib.loads(setting)["mcp_servers"]
        if cli == "grok":
            return tomllib.loads(files[f"{HOME}/.grok/config.toml"])["mcp_servers"]
        place = {"pi": ".pi/agent/mcp.json", "gemini": ".gemini/settings.json", "agy": ".gemini/config/mcp_config.json"}[cli]
        return json.loads(files[f"{HOME}/{place}"])["mcpServers"]

    for cli in CLIS:
        servers = server(cli)
        assert list(servers) == ["board"], cli
        assert (servers["board"]["command"], servers["board"]["args"]) == ("/usr/bin/python3", RELAY), cli


def test_built_in_tools_are_switched_off(paths):
    codex, gemini = adapt("codex", paths["codex"]), adapt("gemini", paths["gemini"])
    assert json.loads(codex["files"]["/opt/models.json"])["models"] == [{
        "slug": "x", "shell_type": "disabled", "apply_patch_tool_type": None, "experimental_supported_tools": [], "tool_mode": "direct",
    }]
    disabled = [codex["argv"][at + 1] for at, word in enumerate(codex["argv"]) if word == "--disable"]
    assert {"shell_tool", "unified_exec", "multi_agent"} <= set(disabled)
    settings = json.loads(gemini["files"][f"{HOME}/.gemini/settings.json"])
    assert settings["tools"] == {"core": ["mcp_board_fix", "mcp_board_look"]}
    off = after(adapt("grok", PROGRAM)["argv"], "--disallowed-tools").split(",")
    assert {"run_terminal_cmd", "read_file", "search_replace", "write", "Agent", "web_fetch"} <= set(off)
    agent_file = adapt("agy", PROGRAM)["files"]["/work/.agents/agents/board/agent.md"].split("---\n")
    front = yaml.safe_load(agent_file[1])
    assert (front["name"], front["tools"], front["excludeDefaultComponents"]) == ("board", [], True)


INIT = {"subtype": "init", "model": "claude-fable-5", "tools": ["mcp__board__fix", "mcp__board__look"]}
PI = {"type": "message_end", "message": {"role": "assistant", "model": "claude-fable-5-2", "thinkingLevel": "high", "usage": {"in": 1}}}
AGY = {"event": "init", "init": {"model": "gemini-4-neon", "tools": ["mcp_board_fix"]}}


@pytest.mark.parametrize("cli, events, said", [
    ("claude", [{"type": "x"}, INIT, {"type": "result", "modelUsage": {"m": 1}}],
     {"reported_model": "claude-fable-5", "other_tools": [], "usage": {"m": 1}}),
    ("claude", [{**INIT, "tools": ["Read", *INIT["tools"], "DeferredToolPlaceholder", "Bash"]}],
     {"reported_model": "claude-fable-5", "other_tools": ["Bash", "Read"]}),
    ("codex", [{"type": "turn.started"}, {"type": "turn.completed", "usage": {"in": 1}}], {"usage": {"in": 1}}),
    ("copilot", [{"type": "session.start", "data": {"selectedModel": "claude-opus-4.8"}}, {"type": "x"}, {"type": "result", "usage": 1}],
     {"reported_model": "claude-opus-4.8", "usage": 1}),
    ("pi", [{"type": "message_end", "message": {"role": "user"}}, {"type": "x"}, PI],
     {"reported_model": "claude-fable-5-2", "reported_effort": "high", "usage": {"in": 1}}),
    ("gemini", [{"type": "init", "model": "gemini-3.1-pro-preview"}, {"type": "x"}, {"type": "result", "stats": {"in": 1}}],
     {"reported_model": "gemini-3.1-pro-preview", "usage": {"in": 1}}),
    ("grok", [{"subtype": "init", "model": "grok-4.7", "tools": ["search_tool", "use_tool", "board__look", "bash"]}, {"type": "x"}, {"type": "result", "modelUsage": 1}],
     {"reported_model": "grok-4.7", "other_tools": ["bash"], "usage": 1}),
    ("agy", [AGY, {"event": "x"}, {"event": "result", "result": {"usage": {"in": 1}}}],
     {"reported_model": "gemini-4-neon", "other_tools": [], "usage": {"in": 1}}),
    ("agy", [{**AGY, "init": {"model": "m", "tools": ["run_command", "mcp_board_look"]}}],
     {"reported_model": "m", "other_tools": ["run_command"]}),
])
def test_what_the_cli_says_about_itself(paths, cli, events, said):
    output = b"a line that is no event\n" + b"\n".join(json.dumps(event).encode() for event in events)
    assert adapt(cli, paths[cli])["report"](output) == said


@pytest.mark.parametrize("cli", CLIS)
def test_a_cli_that_does_not_name_its_model_cannot_pass(paths, cli):
    """An empty ``reports`` switches the model check off, so only codex, which never says it, has one."""
    assert "reported_model" not in adapt(cli, paths[cli])["report"](b'{"type": "x"}\n')
    assert (Agent(cli).settings["reports"] == "") is (cli == "codex")


@pytest.mark.parametrize("cli, event", [("claude", INIT), ("grok", INIT), ("agy", AGY)])
def test_a_cli_that_does_not_list_its_tools_cannot_pass(cli, event):
    event = json.loads(json.dumps(event))
    del event.get("init", event)["tools"]
    with pytest.raises(KeyError):  # then no model is recorded, and the session ends as agent_error
        adapt(cli, PROGRAM)["report"](json.dumps(event).encode())


# --- where the program lies ---


def mounts(cli, path):
    return {target: source for source, target in adapt(cli, path)["read_only"]}


def refused(cli, path):
    with pytest.raises(Refused) as error:
        adapt(cli, path)
    return str(error.value)


@pytest.mark.parametrize("cli", ["claude", "codex", "copilot", "grok", "agy"])
def test_a_script_is_no_program_that_can_run_alone(home, cli):
    assert refused(cli, script(home / "bin/start", "exec something")) == "start is not a standalone program"


def test_the_program_of_copilot_can_lie_inside_its_package(home):
    inner = link(home / "copilot/node_modules/@github/copilot-linux-x64/copilot")
    assert mounts("copilot", script(home / "copilot/index.js", "")) == {"/opt/agent/copilot": str(inner)}


def test_a_wrapper_script_before_the_program_is_passed_over(home, monkeypatch):
    monkeypatch.setenv("PATH", f"{home / 'bin'}:{home / 'empty'}:{home / 'npm'}")
    script(home / "bin/copilot", "echo 9.9.9")
    script(home / "lib/copilot/loader.js", "echo 1.0.129")
    inner = link(home / "lib/copilot/node_modules/@github/copilot-linux-x64/copilot")
    link(home / "npm/copilot", home / "lib/copilot/loader.js")
    write(home / ".copilot/config.json", {})
    launch = Agent("copilot").launch(["fix"], 60, qualified_only=False)
    assert (launch.version, launch.read_only[0]) == ("1.0.129", (str(inner), "/opt/agent/copilot"))
    (home / "npm/copilot").unlink()
    assert refusal(Agent("copilot"), qualified_only=False) == "copilot is not a standalone program"


@pytest.mark.parametrize("place", ["bin/codex", ".local/bin/codex"])
def test_a_single_codex_file_does_not_bring_the_home_folder_along(home, place):
    link(home / place)
    assert refused("codex", home / place) == "the codex release folder was not found"


def test_codex_is_mounted_with_its_release_folder(paths, home):
    assert mounts("codex", paths["codex"]) == {"/opt/agent": str(home / "codex")}


@pytest.mark.parametrize("printed", ["no json", "{}", "[]"])
def test_a_codex_without_a_model_list_is_refused(home, monkeypatch, printed):
    monkeypatch.chdir(home)
    assert refused("codex", codex_release(home, printed)).startswith("cannot read the model list of codex: ")


@pytest.mark.parametrize("release, launcher", [
    ("", "bin/pi"), ("pi", "pi/node_modules/.bin/pi"), (".pi/agent/install/releases/1.4.0", ".pi/agent/bin/pi"),
])
def test_only_the_modules_of_pi_are_mounted(home, release, launcher):
    """Also when they lie in the home folder itself, and with the vendor's launcher beside the releases."""
    link(home / "bin/node")
    write(home / release / "node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js")
    write(home / ".pi/agent/install/current-version", "1.4.0\n")
    script(home / launcher, "")
    assert mounts("pi", home / launcher) == {
        "/opt/agent/node_modules": str(home / release / "node_modules"), "/opt/node": str(PROGRAM),
    }


def test_a_package_or_node_that_is_missing_is_refused(home, paths):
    assert refused("pi", home / "bin/pi") == "the pi release folder or node was not found"
    assert refused("gemini", home / "bin/gemini") == "the gemini-cli package folder or node was not found"
    (home / "bin/node").unlink()
    assert refused("pi", paths["pi"]) == "the pi release folder or node was not found"
    assert refused("gemini", paths["gemini"]) == "the gemini-cli package folder or node was not found"


# --- in the real sandbox ---


@pytest.fixture
def sandbox_path(bwrap, home, monkeypatch):
    monkeypatch.setenv("PATH", f"{home}/bin:/usr/bin:/bin")


def stand_in(monkeypatch, cli, code):
    """Keep what the adapter builds, but let the stand-in run instead of the program."""
    adapter = agents._ADAPTERS[cli]

    def build(path, settings, tools):
        parts = adapter(path, settings, tools)
        parts["argv"] = ["/usr/bin/python3", "-I", "/opt/agent.py", code, "{goal}"]
        parts["read_only"].append((fake_agent.__file__, "/opt/agent.py"))
        return parts

    monkeypatch.setitem(agents._ADAPTERS, cli, build)


@pytest.mark.parametrize("cli", CLIS)
def test_the_files_of_every_cli_have_their_place_in_the_sandbox(sandbox_path, tmp_path, monkeypatch, paths, cli):
    parts = adapt(cli, paths[cli])
    places = [target for _, target in parts["read_only"]] + list(parts.get("files", {}))
    settings = Agent(cli).settings
    stand_in(monkeypatch, cli, f"call(missing=[p for p in {places!r} if not os.access(p, os.R_OK)])")

    class Cli:
        def launch(self, tools, seconds):
            parts = agents._ADAPTERS[cli](paths[cli], settings, tools)
            return agents.Launch(cli=cli, version="1", model="m", effort="max", **parts)

    Cli.cli, missing = cli, []
    tool = AgentTool("fix", "", {"type": "object"}, lambda arguments: missing.append(arguments["missing"]) or "ok")
    result = run_session(TakeoverRequest("g", [tool], 20, 1), Cli(), tmp_path / "audit.json")
    assert (result.end_reason, result.audit["detail"], missing) == ("done", "", [[]])


def test_the_login_reaches_the_cli_and_nothing_else(sandbox_path, home, tmp_path, monkeypatch, caplog):
    secret, other = os.urandom(12).hex(), os.urandom(12).hex()
    agent = claude_with(home, {"claudeAiOauth": {"accessToken": secret, "expiresAt": in_ms(3600)}, "mcpOAuth": other})
    link(home / "bin/claude")
    stand_in(monkeypatch, "claude", (
        "login = json.load(open(os.environ['HOME'] + '/.claude/.credentials.json')); init('claude-fable-5');"
        "call(entries=list(login), size=len(login['claudeAiOauth']['accessToken']))"
    ))
    folder = tempfile.mkdtemp()
    monkeypatch.setattr(tempfile, "tempdir", folder)
    seen, found = [], []

    def look(arguments):
        """Search what other programs of the host could read during the session."""
        seen.append(arguments)
        for path in [*Path("/proc").glob("[0-9]*/cmdline"), *Path(folder).rglob("*"), *Path("/dev/shm").iterdir()]:
            try:
                text = path.read_bytes()
            except OSError:
                continue
            if secret.encode() in text or other.encode() in text:
                found.append(str(path))
        raise StopTakeover

    with caplog.at_level(0):
        result = run_session(TakeoverRequest("g", [AgentTool("fix", "", {}, look)], 20, 3), agent, tmp_path / "audit.json")
    shutil.rmtree(folder)
    assert result.completed, result.audit
    assert seen == [{"entries": ["claudeAiOauth"], "size": len(secret)}]
    assert found == []
    said = (tmp_path / "audit.json").read_text() + caplog.text
    assert secret not in said and other not in said


@pytest.mark.parametrize("then, end_reason, passed", [
    ("call('confirm', code=code)", "done", True), ("call('confirm', code='0000')", "done", False), ("", "done", False),
    ("sys.exit(1)", "agent_error", False), ("init('other-model', []); call('confirm', code=code)", "agent_error", False),
])
def test_agent_check_wants_the_right_code_from_the_cli(sandbox_path, home, tmp_path, monkeypatch, then, end_reason, passed):
    claude(home, expiresAt=in_ms(3600))
    stand_in(monkeypatch, "claude", f"init('claude-fable-5', []); code = sys.argv[2].split('code ')[1][:8]; {then}")
    result, good = agents.check("claude", tmp_path / "audit.json")
    assert (result.end_reason, good) == (end_reason, passed)
    assert (tmp_path / "audit.json").exists()


@pytest.mark.parametrize("enabled", ["use: claude\n", "use: codex\n", ""])
def test_agent_check_uses_the_operator_s_settings_for_that_cli(home, tmp_path, monkeypatch, enabled):
    """Also before the CLI is enabled: a check of other settings would say nothing about the later runs."""
    config(home, enabled + "claude: {model: opus}\ncodex: {model: x}\n")
    used = []

    def not_started(_request, agent, _audit_file, **options):
        used.append((agent.cli, agent.settings["model"], options))
        return TakeoverResult("refused", {})

    monkeypatch.setattr(agents, "run_session", not_started)
    assert agents.check("claude", tmp_path / "audit.json")[1] is False
    assert used == [("claude", "opus", {"qualified_only": False})]
