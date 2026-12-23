"""Orchestrator — central coordinator for plugin loading, test scheduling, and monitoring.

The heavy lifting is delegated to:
- ``case_utils``       — pure helpers for case filtering and ID handling
- ``runner_selector``  — agent/runner selection and policy resolution
- ``execution_engine`` — per-case execution with retry and timeout escalation

This module keeps the public API identical to pre-split versions so that
``from testpilot.core.orchestrator import Orchestrator`` continues to work.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Literal, TypeVar

from testpilot.core.case_utils import (
    case_aliases as _case_aliases,
    case_matches_requested_ids as _case_matches_requested_ids,
    safe_float as _safe_float,
    safe_int as _safe_int,
    sanitize_case_id as _sanitize_case_id,
)
from testpilot.core.execution_engine import ExecutionEngine
from testpilot.core.advisory import AdvisoryCollector
from testpilot.core.hook_policy import HookDispatcher, build_hook_policy
from testpilot.core.plugin_loader import PluginLoader
from testpilot.core.remediation import RuntimeRemediationCoordinator, tier2_support
from testpilot.core.tier2_recovery import (
    Tier2RecoveryContext,
    parse_tier2_plan,
)
from testpilot.core.usage_ledger import UsageLedger
from testpilot.core.runner_selector import (
    DEFAULT_EXECUTION_POLICY,
    RunnerSelector,
)
from testpilot.core.testbed_bootstrap import effective_testbed
from testpilot.core.testbed_config import TestbedConfig
from testpilot.takeover import bind as bind_takeover
from testpilot.takeover.agents import enabled_agent

log = logging.getLogger(__name__)

# 預設路徑（相對於專案根目錄）
DEFAULT_PLUGINS_DIR = "plugins"
DEFAULT_CONFIG_DIR = "configs"

# Re-export for backward compatibility
__all__ = ["Orchestrator", "DEFAULT_EXECUTION_POLICY"]

T = TypeVar("T")


class AgentCallSkipped(RuntimeError):
    def __init__(self, reason: Literal["no_agent", "circuit_breaker"]):
        super().__init__(reason)
        self.reason = reason


class AgentProviderCallError(RuntimeError):
    """Provider/SDK/session failure that opens the run circuit."""

    def __init__(self, error_type: str):
        super().__init__(error_type)
        self.error_type = error_type


class AgentResponseValidationError(ValueError):
    """Purpose-schema rejection that leaves the provider circuit closed."""

    def __init__(self, error_type: str):
        super().__init__(error_type)
        self.error_type = error_type


class AgentRequestValidationError(ValueError):
    """Local request validation failure before any provider interaction."""


class Orchestrator:
    """主編排器：載入 plugin、排程測試、協調監控與報告。

    Delegates runner selection to :class:`RunnerSelector` and per-case
    execution to :class:`ExecutionEngine`.
    """

    def __init__(
        self,
        project_root: Path | str | None = None,
        plugins_dir: Path | str | None = None,
        config_path: Path | str | None = None,
    ) -> None:
        self.root = Path(project_root) if project_root is not None else Path.cwd()
        self.plugins_dir = Path(plugins_dir) if plugins_dir else self.root / DEFAULT_PLUGINS_DIR
        self.config = TestbedConfig(config_path or self.root / DEFAULT_CONFIG_DIR / "testbed.yaml")
        self._config_nobody_chose = self.config if config_path is None else None
        self.loader = PluginLoader(self.plugins_dir)
        self.runner_selector = RunnerSelector(self.plugins_dir)
        self.execution_engine = ExecutionEngine(self.config)
        # Loud surfacing (#16): track general SDK session foundation failures at
        # run scope. Current remediation policy may still use an independent,
        # tool-denied tier-2 one-shot session (#4).
        self.agent_session_degraded: dict[str, Any] = {"degraded": False, "reason": ""}
        self.usage_ledger = UsageLedger()
        self.agent_circuit_open = False
        self.agent_circuit_error_type = ""
        self.agent_recovery_support: dict[str, Any] = {}
        self._reset_run_state()

    def _reset_run_state(self) -> None:
        """Reset per-run state at the start of each run.

        ``agent_session_degraded`` (#16) is run-scoped, not instance-scoped:
        without this reset a reused Orchestrator instance would leak a prior
        run's degraded status into the next run's payload.
        """
        self.agent_session_degraded = {"degraded": False, "reason": ""}
        self.usage_ledger = UsageLedger()
        self.agent_circuit_open = False
        self.agent_circuit_error_type = ""
        self.agent_recovery_support = {}


    def _build_execution_engine(
        self,
        *,
        plugin_name: str,
        plugin: Any,
        agent_config: dict[str, Any],
        run_id: str,
        case_id: str,
        runner: dict[str, Any],
        provider_config: dict[str, Any] | None,
    ) -> ExecutionEngine:
        policy = build_hook_policy(agent_config)
        dispatcher = HookDispatcher(policy)
        advisory_collector = AdvisoryCollector()
        advisory_handler = advisory_collector.to_hook_handler()
        dispatcher.register("on_failure", advisory_handler)
        dispatcher.register("post_case", advisory_handler)

        remediation_policy = agent_config.get("remediation", {})
        if not isinstance(remediation_policy, dict):
            remediation_policy = {}
        raw_tier2_policy = remediation_policy.get("tier2", {})
        tier2_policy = (
            dict(raw_tier2_policy)
            if isinstance(raw_tier2_policy, dict)
            else {}
        )
        timeout_seconds, timeout_warning = self._normalize_tier2_timeout_seconds(
            tier2_policy.get("timeout_seconds", 60.0)
        )
        tier2_policy["timeout_seconds"] = timeout_seconds
        if timeout_warning:
            tier2_policy["_warnings"] = [timeout_warning]
        if tier2_policy:
            remediation_policy = dict(remediation_policy)
            remediation_policy["tier2"] = tier2_policy
        support = tier2_support(plugin, remediation_policy)
        support_map = getattr(self, "agent_recovery_support", None)
        if support_map is None:
            support_map = self.agent_recovery_support = {}
        support_map[case_id] = support
        tier2_requester = None
        adapter = getattr(self, "agent_adapter", None)
        if support.supported and adapter is not None:
            def tier2_requester(prompt, context):
                if self.agent_circuit_open:
                    raise AgentCallSkipped("circuit_breaker")
                try:
                    raw = adapter(prompt, timeout_seconds=timeout_seconds)
                except Exception as exc:
                    self.agent_circuit_open = True
                    self.agent_session_degraded = {"degraded": True, "reason": type(exc).__name__}
                    raise AgentProviderCallError(type(exc).__name__) from None
                try:
                    parse_tier2_plan(raw, capability_schemas=Tier2RecoveryContext.from_mapping(context).capability_schemas, max_actions=max(0, _safe_int(tier2_policy.get("max_actions"), 3)))
                except Exception as exc:
                    raise AgentResponseValidationError(type(exc).__name__) from None
                return raw
        remediation = RuntimeRemediationCoordinator(
            plugin=plugin,
            topology=self.config,
            policy=remediation_policy,
            tier2_requester=tier2_requester,
        )
        for hook_name, handler in (
            ("pre_case", remediation.handle_pre_case),
            ("on_failure", remediation.handle_on_failure),
            ("on_retry", remediation.handle_on_retry),
            ("post_case", remediation.handle_post_case),
        ):
            dispatcher.register(hook_name, handler)
        takeover = bind_takeover(
            plugin, self.config, getattr(self, "agent", None),
            Path(self.plugins_dir) / plugin_name / "reports" / run_id / "agent_takeover",
        )
        self.execution_engine = ExecutionEngine(self.config, dispatcher, takeover)
        log.debug(
            "execution engine rebuilt for %s hooks=%s",
            plugin_name,
            dispatcher.registered_hooks,
        )
        return self.execution_engine

    @staticmethod
    def _normalize_tier2_timeout_seconds(value: Any) -> tuple[float, str]:
        default_timeout = 60.0
        try:
            normalized = float(value)
        except (TypeError, ValueError):
            return (
                default_timeout,
                "tier2.timeout_seconds invalid; using default 60.0",
            )
        if not math.isfinite(normalized) or normalized <= 0:
            return (
                default_timeout,
                "tier2.timeout_seconds invalid; using default 60.0",
            )
        if normalized > 600.0:
            return (
                float(600.0),
                (
                    "tier2.timeout_seconds exceeded one-shot limit; "
                    f"clamped to {float(600.0):.1f}"
                ),
            )
        return normalized, ""

    # -- discovery -------------------------------------------------------------

    def discover_plugins(self) -> list[str]:
        """列出所有可用 plugin。"""
        return self.loader.discover()

    def list_cases(self, plugin_name: str) -> list[dict[str, Any]]:
        """載入指定 plugin 並列出其 test cases。"""
        plugin = self.loader.load(plugin_name)
        return plugin.discover_cases()

    # -- backward-compatible static/class delegates ----------------------------
    # Existing tests call e.g. ``Orchestrator._safe_int(...)``; keep them
    # working by delegating to the new ``case_utils`` module.

    @staticmethod
    def _safe_int(value: Any, default: int) -> int:
        return _safe_int(value, default)

    @staticmethod
    def _safe_float(value: Any, default: float) -> float:
        return _safe_float(value, default)

    @staticmethod
    def _sanitize_case_id(case_id: str) -> str:
        return _sanitize_case_id(case_id)

    @staticmethod
    def _case_aliases(case: dict[str, Any]) -> list[str]:
        return _case_aliases(case)

    @classmethod
    def _case_matches_requested_ids(
        cls,
        case: dict[str, Any],
        requested_ids: set[str],
    ) -> bool:
        return _case_matches_requested_ids(case, requested_ids)

    # -- execution delegates (backward compat) ---------------------------------

    def _attempt_timeout_seconds(
        self,
        *,
        steps_count: int,
        attempt_index: int,
        execution_policy: dict[str, Any],
    ) -> float:
        return ExecutionEngine.attempt_timeout_seconds(
            steps_count=steps_count,
            attempt_index=attempt_index,
            execution_policy=execution_policy,
        )

    @staticmethod
    def _write_case_trace(path: Path, payload: dict[str, Any]) -> None:
        ExecutionEngine.write_case_trace(path, payload)

    # -- public entry point ----------------------------------------------------

    def run(
        self,
        plugin_name: str,
        case_ids: list[str] | None = None,
        *,
        repeat: int | None = None,
        duration: float | None = None,
        stop_on_fail: bool = False,
        provider_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run the selected cases once, or for several rounds.

        Every round goes through the same path whether core or a plugin-owned runner
        decides the order of the cases.
        """
        if repeat is None and duration is None:
            return self._run_round(plugin_name, case_ids, 1, provider_config)
        from testpilot.core.repeat import run_rounds

        return run_rounds(
            lambda index: self._run_round(plugin_name, case_ids, index, provider_config),
            plugin=self.loader.load(plugin_name),
            plugin_name=plugin_name,
            repeat=repeat,
            duration=duration,
            stop_on_fail=stop_on_fail,
        )

    def _run_round(
        self, plugin_name: str, case_ids: list[str] | None, index: int, provider_config: Any
    ) -> dict[str, Any]:
        from testpilot.core import run_loop

        self._reset_run_state()
        self.agent = enabled_agent()
        plugin = self.loader.load(plugin_name)
        if self.config is self._config_nobody_chose and getattr(plugin, "plugin_root", None):
            configs = self.root / DEFAULT_CONFIG_DIR
            self.config = TestbedConfig(effective_testbed(Path(plugin.plugin_root), plugin_name, configs))
            self._config_nobody_chose = self.config
        bound = run_loop.bind(plugin, self)
        runner = getattr(plugin, "create_runner", lambda: None)() if bound else None
        if bound and runner is None:
            plugin.create_reporter()  # existing tests pin this early call and the second load below
        return run_loop.run(
            self, plugin_name, case_ids, provider_config,
            prebound_plugin=plugin, bound=bound, runner=runner, round_index=index,
        )
