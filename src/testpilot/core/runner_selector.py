"""RunnerSelector — agent/runner selection and policy resolution."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from testpilot.core.case_utils import safe_float, safe_int
from testpilot.core.results import PluginContractError

log = logging.getLogger(__name__)

DEFAULT_EXECUTION_POLICY: dict[str, Any] = {
    "scope": "per_case",
    "mode": "sequential",
    "max_concurrency": 1,
    "failure_policy": "retry_then_fail_and_continue",
    "retry": {
        "max_attempts": 2,
        "backoff_seconds": 5,
    },
    "timeout": {
        "base_seconds": 120,
        "per_step_seconds": 45,
        "retry_multiplier": 1.25,
        "max_seconds": 900,
    },
}


def section(config: dict[str, Any], name: str) -> dict[str, Any]:
    """A nested mapping of agent-config.yaml; empty when it is missing or something else."""
    value = config.get(name)
    return value if isinstance(value, dict) else {}


class RunnerSelector:
    """Resolve agent-config, build execution policy, and select runner per case."""

    def __init__(self, plugins_dir: Path) -> None:
        self.plugins_dir = plugins_dir

    # -- agent config -----------------------------------------------------------

    def load_agent_config(self, plugin_name: str, plugin: Any | None = None) -> dict[str, Any]:
        plugin_root = getattr(plugin, "plugin_root", None)
        base_dir = Path(plugin_root) if plugin_root is not None else self.plugins_dir / plugin_name
        path = base_dir / "agent-config.yaml"
        if not path.exists():
            return {}
        try:
            content = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise PluginContractError(f"agent-config.yaml cannot be read: {type(exc).__name__}") from exc
        if content is not None and not isinstance(content, dict):
            raise PluginContractError(f"agent-config.yaml must be a mapping, got {type(content).__name__}")
        return content or {}

    # -- execution policy -------------------------------------------------------

    def build_execution_policy(self, agent_config: dict[str, Any]) -> dict[str, Any]:
        execution = section(agent_config, "execution")
        retry, timeout = section(execution, "retry"), section(execution, "timeout")
        defaults = DEFAULT_EXECUTION_POLICY
        return {
            "scope": str(execution.get("scope", defaults["scope"])),
            "mode": str(execution.get("mode", defaults["mode"])),
            "max_concurrency": max(1, safe_int(execution.get("max_concurrency"), 1)),
            "failure_policy": str(execution.get("failure_policy", defaults["failure_policy"])),
            "retry": {
                "max_attempts": max(1, safe_int(retry.get("max_attempts"), 2)),
                "backoff_seconds": max(0.0, safe_float(retry.get("backoff_seconds"), 5.0)),
            },
            "timeout": {
                "base_seconds": max(1.0, safe_float(timeout.get("base_seconds"), 120.0)),
                "per_step_seconds": max(0.0, safe_float(timeout.get("per_step_seconds"), 45.0)),
                "retry_multiplier": max(
                    1.0, safe_float(timeout.get("retry_multiplier"), 1.25)
                ),
                "max_seconds": max(1.0, safe_float(timeout.get("max_seconds"), 900.0)),
            },
        }
