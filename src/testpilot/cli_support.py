"""Shared CLI support helpers for plugin command registration."""

from __future__ import annotations

import logging
from typing import Any

import click
from testpilot._plain import Console

from testpilot.core.orchestrator import Orchestrator
from testpilot.core.plugin_base import IncompatiblePluginError
from testpilot.core.plugin_loader import OLDER_SDK_HINT, PluginLoader
from testpilot.core.results import CaseSelectionError
from testpilot.core.testbed_bootstrap import effective_testbed
from testpilot.core.testbed_config import TestbedConfig
from testpilot.takeover.agents import AgentSettingsError

console = Console()
log = logging.getLogger(__name__)


def run_command_guidance() -> str:
    return (
        "Correct format:\n"
        "  testpilot run <plugin_name> [--case <case_id>]\n\n"
        "Example:\n"
        "  testpilot run sample_echo --case echo-hello\n\n"
        "Tip:\n"
        "  testpilot list-cases sample_echo"
    )

class CliRegistrar:
    """Register installed plugin-owned click commands on the testpilot root group."""

    def __init__(self, root: click.Group) -> None:
        self._root = root

    def add_command(self, command: click.Command) -> None:
        self._root.add_command(command)

    def add_group(self, group: click.Group) -> None:
        self._root.add_command(group)


def load_registered_plugin(plugin_name: str) -> Any:
    """Load a plugin from the installed testpilot.plugins entry points."""
    try:
        return PluginLoader.for_entry_points().load(plugin_name)
    except (FileNotFoundError, IncompatiblePluginError, TypeError, ValueError) as exc:
        raise click.UsageError(str(exc)) from exc
    except Exception as exc:
        log.debug("plugin not loaded", exc_info=True)
        raise click.UsageError(
            f"plugin {plugin_name!r} cannot be loaded: {type(exc).__name__}: {exc}; {OLDER_SDK_HINT}"
        ) from exc


def get_orchestrator(ctx: Any, plugin_name: str | None = None) -> Orchestrator:
    """Build an Orchestrator with the testbed that belongs to *plugin_name*."""
    root = ctx.obj["root"]
    if plugin_name is None:
        return Orchestrator(project_root=root)
    plugin = load_registered_plugin(plugin_name)
    testbed = effective_testbed(plugin.plugin_root, plugin_name, root / "configs")
    orchestrator = Orchestrator(project_root=root)
    orchestrator.config = orchestrator._config_nobody_chose = TestbedConfig(testbed)
    return orchestrator


EXIT_FAILED, EXIT_NOT_FINISHED, EXIT_INTERRUPTED = 1, 3, 130


def exit_code(result: dict[str, Any]) -> int:
    """0 every selected case passed, 1 a case failed, 3 the run has no complete result."""
    if result["overall"] == "PASS":
        return 0
    finished = (
        result["status"] == "ok" and result["results"] and not result["unfinished_case_ids"]
        and "Incomplete" not in result.get("round_counts", ())
    )
    return EXIT_FAILED if finished else EXIT_NOT_FINISHED


def run_plugin_cases(
    ctx: Any,
    plugin_name: str,
    case_ids: tuple[str, ...],
    *,
    repeat: int | None = None,
    duration: float | None = None,
    stop_on_fail: bool = False,
) -> None:
    """Run plugin cases and end the process with the code :func:`exit_code` gives."""
    try:
        orch = get_orchestrator(ctx, plugin_name)
        result = orch.run(
            plugin_name, list(case_ids) or None,
            repeat=repeat, duration=duration, stop_on_fail=stop_on_fail,
        )
        code = exit_code(result)
    except (CaseSelectionError, AgentSettingsError) as exc:
        raise click.UsageError(str(exc)) from exc
    except click.ClickException:
        raise
    except Exception as exc:
        result, code = getattr(exc, "run_payload", {}), EXIT_NOT_FINISHED
        log.debug("run failed", exc_info=True)
        click.echo(f"error: {type(exc).__name__}: {exc}", err=True)
    except BaseException as exc:
        result, code = getattr(exc, "run_payload", {}), EXIT_INTERRUPTED
    click.echo(f"{plugin_name}: {result.get('overall', 'FAIL')} ({result.get('status', 'error')})")
    for name, label in (("reason", "reason"), ("report_error", "report"), ("artifact_dir", "results")):
        if result.get(name):
            click.echo(f"{label}: {result[name]}")
    ctx.exit(code)
