"""``testpilot skill`` and ``testpilot agent-check``, and the places that name them (#74, #68)."""
from __future__ import annotations

import importlib.metadata
from pathlib import Path

from click.testing import CliRunner
import pytest

from testpilot import cli
from testpilot.takeover import agents
from testpilot.takeover.session import TakeoverResult

NAME = "testpilot-plugin-authoring"


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """A distribution whose files live in tmp_path, as after any kind of installation."""
    class Core:
        def locate_file(self, name):
            return tmp_path / name

    monkeypatch.setattr(importlib.metadata, "distribution", lambda _name: Core())
    return tmp_path / "testpilot" / "_skills" / NAME


def test_skill_prints_only_the_path(installed):
    installed.mkdir(parents=True)
    (installed / "SKILL.md").write_text("x")
    done = CliRunner().invoke(cli.main, ["skill"])
    assert (done.exit_code, done.output) == (0, f"{installed / 'SKILL.md'}\n")
    assert cli._packaged_skill() == installed / "SKILL.md"


def test_skill_missing_from_the_installation_is_an_error(installed):
    done = CliRunner().invoke(cli.main, ["skill"])
    assert done.exit_code == 1 and "the skill is not part of this installation" in done.output


def test_skill_without_an_installed_core_is_an_error(monkeypatch):
    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "distribution", missing)
    assert CliRunner().invoke(cli.main, ["skill"]).exit_code == 1


def test_help_and_empty_plugin_list_name_the_skill(monkeypatch, tmp_path):
    assert "'testpilot skill'" in CliRunner().invoke(cli.main, ["--help"]).output
    monkeypatch.setattr("testpilot.core.orchestrator.Orchestrator.discover_plugins", lambda self: [])
    done = CliRunner().invoke(cli.main, ["--root", str(tmp_path), "list-plugins"])
    assert "No plugins found." in done.output and "'testpilot skill'" in done.output


def _outcome(reason, detail="", passed=False):
    audit = {"cli": "claude", "version": "1.2.3", "model": "m", "effort": "max", "detail": detail}
    return lambda _cli, _audit_file: (TakeoverResult(reason, audit), passed)


@pytest.mark.parametrize("reason, detail, said", [
    ("timeout", "", "failed: timeout"),
    ("refused", "claude is not installed", "failed: refused: claude is not installed"),
    ("done", "", "failed: done: the tool was not called with the right code"),
])
def test_agent_check_failure(monkeypatch, reason, detail, said):
    monkeypatch.setattr(agents, "check", _outcome(reason, detail))
    done = CliRunner().invoke(cli.main, ["agent-check", "claude"])
    assert done.exit_code == 1
    assert done.output.splitlines() == [f"audit: {Path.cwd() / 'agent-check-claude.json'}", said]


def test_agent_check_success_prints_the_line_to_add(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(agents, "check", _outcome("done", passed=True))
    done = CliRunner().invoke(cli.main, ["agent-check", "claude"])
    assert done.exit_code == 0
    assert done.output.endswith('\n\nuse: claude\nclaude:\n  qualified: ["1.2.3 m max"]\n')
    assert f"to enable it, put this in {tmp_path}/testpilot/agents.yaml:" in done.output
    assert not (tmp_path / "testpilot").exists()  # it only tells, it never writes


def test_agent_check_of_an_unknown_cli_is_a_usage_error(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    done = CliRunner().invoke(cli.main, ["agent-check", "gemini"])
    assert done.exit_code == 2 and "unsupported CLI gemini; supported: claude, codex, copilot, pi" in done.output
