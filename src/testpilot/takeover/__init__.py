"""Let a plugin hand a broken environment to a headless CLI agent, inside a sandbox."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from testpilot.core.case_utils import sanitize_case_id
from testpilot.core.results import OutcomeUnknown, PluginContractError
from testpilot.takeover.session import Launch, TakeoverRequest, TakeoverResult, run_session
from testpilot.takeover.tools import AgentTool, StopTakeover

__all__ = ["AgentTool", "Launch", "StopTakeover", "TakeoverRequest", "TakeoverResult", "bind", "run_session"]


def bind(plugin: Any, topology: Any, agent: Any, directory: Path) -> Callable[[dict[str, Any], dict[str, Any]], TakeoverResult | None] | None:
    """Return what the engine calls, or None when no CLI is enabled or the plugin never asks."""
    ask = getattr(plugin, "request_takeover", None)
    if agent is None or ask is None:
        return None

    def take_over(case: dict[str, Any], failure: dict[str, Any]) -> TakeoverResult | None:
        request = ask(case, failure, topology)
        if request is None:
            return None
        if not isinstance(request, TakeoverRequest):
            raise PluginContractError(
                f"request_takeover must return None or a TakeoverRequest, got {type(request).__name__}"
            )
        directory.mkdir(parents=True, exist_ok=True)
        result = run_session(request, agent, directory / f"{sanitize_case_id(str(case['id']))}.json")
        if result.end_reason == "outcome_unknown":
            error = OutcomeUnknown(result.audit["detail"])
            error.agent = {**result.summary(), "recovered": False}  # the case keeps its mark
            raise error
        return result

    return take_over
