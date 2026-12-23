"""PluginBase — abstract base class for all test plugins."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
import inspect
from pathlib import Path
import re
from typing import Any, Sequence

from testpilot.core.case_utils import case_matches_requested_ids
from testpilot.core.prepared_run import PreparedRun
from testpilot.core.results import CaseSelectionError

_ABORT_REASON_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_DEFAULT_PLUGIN_ABORT_REASON = "plugin_failure_abort"


class IncompatiblePluginError(Exception):
    """Plugin SDK API version is incompatible or undeclared."""


class PluginBase(ABC):
    """Base contract implemented by TestPilot plugins.

    A plugin owns project-specific test semantics:
    1. discover and load test cases
    2. prepare and verify the test environment
    3. execute test steps
    4. evaluate domain-specific pass/fail conditions
    5. clean up project-owned resources
    """

    api_version: str | None = None

    @property
    @abstractmethod
    def name(self) -> str:
        """Plugin 的唯一識別名稱。"""

    @property
    def version(self) -> str:
        """Plugin 版本。預設 '0.0.0'；子類別可覆寫。"""
        return "0.0.0"

    @property
    def plugin_root(self) -> Path:
        """Plugin 模組所在目錄。"""
        return Path(inspect.getfile(type(self))).resolve().parent

    @property
    def cases_dir(self) -> Path:
        """cases/ 目錄路徑，預設為 plugin 同層的 cases/。"""
        return self.plugin_root / "cases"

    @abstractmethod
    def discover_cases(self) -> list[dict[str, Any]]:
        """掃描 cases/ 目錄，回傳所有 test case 描述（已解析的 YAML dict）。"""

    def setup_env(self, case: dict[str, Any], topology: Any) -> bool:
        """Prepare the environment required by this test case.

        預設實作直接回傳 True（不需佈建）。子類別可覆寫。

        Returns:
            True if setup succeeded.
        """
        return True

    def verify_env(self, case: dict[str, Any], topology: Any) -> bool:
        """環境自檢：驗證測試所需的前置條件是否就緒。

        預設實作直接回傳 True（不需驗證）。子類別可覆寫。

        Returns:
            True if environment is ready.
        """
        return True

    def project_hook_payload(
        self, hook_name: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Project a detached lifecycle-hook envelope for public observation.

        ``payload`` has exactly two top-level keys: ``data`` contains the
        lifecycle hook payload and ``context`` contains plain fields matching
        :class:`HookContext` (``hook_name``, ``case_id``, ``plugin_name``,
        ``attempt_index``, ``step_id``, ``runner``, and ``extra``). Return the
        same two-part shape. Core never gives this method the evaluator's live
        case or step-result objects, and it passes only the returned context to
        the hook callback.

        The default is an identity projection for legacy plugins. Plugins that
        hold private evidence should override this method and remove or replace
        sensitive fields from both parts of the envelope. Core fails closed
        with a finite reason if copying or projection fails or returns a
        malformed envelope; it does not fall back to the raw payload.
        """
        del hook_name
        return payload

    @abstractmethod
    def execute_step(self, case: dict[str, Any], step: dict[str, Any], topology: Any) -> dict[str, Any]:
        """執行單一測試步驟。

        Returns:
            dict with keys: success (bool), output (str), captured (dict), timing (float)
        """

    @abstractmethod
    def evaluate(self, case: dict[str, Any], results: dict[str, Any]) -> bool:
        """依 pass_criteria 評估測試結果。

        Returns:
            True if all criteria pass.
        """

    def teardown(
        self, case: dict[str, Any], topology: Any
    ) -> Mapping[str, Any] | None:
        """Clean up test state.

        API 1.5 plugins may return a bounded failure mapping with ``status``
        ``failed`` or ``unknown``. ``None`` remains successful legacy cleanup.
        """

    # -- optional live remediation hooks --------------------------------------

    def request_remediation_decision(
        self,
        case: dict[str, Any],
        failure_snapshot: Any,
        topology: Any,
        *,
        runner: dict[str, Any] | None = None,
        remediation_policy: dict[str, Any] | None = None,
    ) -> Any:
        """Optional agent-backed remediation proposal hook.

        Default implementation is disabled. Plugins may override to return a
        structured remediation decision dict. Deterministic validation still
        happens in the core coordinator.
        """
        del case, failure_snapshot, topology, runner, remediation_policy
        return None

    def build_remediation_decision(
        self,
        case: dict[str, Any],
        failure_snapshot: Any,
        topology: Any,
        *,
        runner: dict[str, Any] | None = None,
        remediation_policy: dict[str, Any] | None = None,
    ) -> Any:
        """Optional builtin fallback for safe remediation decisions."""
        del case, failure_snapshot, topology, runner, remediation_policy
        return None

    def execute_remediation(
        self,
        case: dict[str, Any],
        decision: Any,
        topology: Any,
    ) -> dict[str, Any]:
        """Execute a previously approved remediation decision.

        Default implementation is a safe no-op. Plugins should override if they
        support live environment repair between retry attempts.
        """
        del case, decision, topology
        return {
            "success": False,
            "verify_after": None,
            "comment": "live remediation not supported",
            "actions": [],
        }

    def build_tier2_remediation_context(
        self,
        case: dict[str, Any],
        failure_snapshot: Any,
        topology: Any,
        *,
        runner: dict[str, Any] | None = None,
        remediation_policy: dict[str, Any] | None = None,
    ) -> Any:
        """Return bounded domain context and an environment capability catalog.

        Core owns prompt construction and the LLM call. The default keeps tier-2
        disabled until a plugin explicitly advertises its environment-only
        recovery capabilities.
        """
        del case, failure_snapshot, topology, runner, remediation_policy
        return None

    def execute_tier2_remediation(
        self,
        case: dict[str, Any],
        plan: Any,
        topology: Any,
    ) -> dict[str, Any]:
        """Execute a core-validated tier-2 environment repair plan."""
        del case, plan, topology
        return {
            "success": False,
            "comment": "tier-2 remediation not supported",
            "actions": [],
        }

    def request_takeover(self, case: dict[str, Any], failure: dict[str, Any], topology: Any) -> Any:
        """Ask for an agent after setup_env or verify_env returned False on the last attempt.

        Return a TakeoverRequest, or None to let the case fail as it stands. Core
        calls verify_env again afterwards; what the agent says is never a result.
        """
        del case, failure, topology
        return None

    # -- optional case-level hooks --------------------------------------------

    def validate_case(self, case: dict[str, Any]) -> None:
        """case 載入後的 plugin 專屬驗證；違規時 raise。default no-op。"""
        del case
        return None

    def execution_policy(self, case: dict[str, Any]) -> dict[str, Any]:
        """plugin 宣告自身執行約束（concurrency/mode/runner 等）。default 中性（無約束）。"""
        del case
        return {}

    def register_cli(self, registrar: Any) -> None:
        """plugin 註冊 install-time CLI 子命令。default 不註冊。"""
        del registrar
        return None

    def bind_project_root(self, project_root: Path | str | None) -> None:
        """Receive the active operator project root before a run starts.

        Core invokes this optional context hook before dispatching a run and
        again before ``prepare_run``. Plugins may use it for run-start work
        such as preflight artifacts. The default is a no-op so existing
        plugins keep their behavior and method signatures.
        """
        del project_root

    def bind_testbed_config(self, topology: Any) -> None:
        """Receive the active, already-loaded testbed configuration for a run.

        Core calls this after run-capability admission and before custom runner
        construction or plugin preparation. The default is a no-op so existing
        plugins retain their behavior.
        """
        del topology

    def verify_install(self) -> list[tuple[bool, str]]:
        """Return plugin-owned install-health checks for testpilot --verify-install."""
        return []

    # -- optional overridable reporter -----------------------------------------

    def create_reporter(self) -> Any:
        """Return a reporter instance for this plugin.

        Defaults to None (use orchestrator default). Override to provide
        a plugin-specific reporter implementing the IReporter protocol.
        """
        return None

    def create_runner(self) -> Any:
        """Return a runner that owns the full run loop, or None.

        Plugins that drive their own run/report pipeline override this.
        Default None → orchestrator uses skeleton behavior.
        """
        return None

    #: Dotted testbed keys whose values may be copied into the run record.
    testbed_report_keys: tuple[str, ...] = ()

    def report_template(self) -> Path | None:
        """Path of a ``.md`` or ``.html`` template that core fills, or None."""
        return None

    def report_fields(self, row: dict[str, Any] | None) -> dict[str, Any]:
        """Values for ``{{plugin.<name>}}``: called with None for the run, then once per row."""
        del row
        return {}

    def prepare_run(self, case_ids: Sequence[str] | None) -> PreparedRun:
        """Discover and optionally filter cases without mutating source files."""
        cases = self.discover_cases()
        if case_ids:
            wanted = [str(case_id).strip() for case_id in case_ids]
            unknown = [w for w in wanted if not any(case_matches_requested_ids(c, {w}) for c in cases)]
            if unknown:
                raise CaseSelectionError(
                    f"no such case: {', '.join(unknown)}; see 'testpilot list-cases {self.name}'"
                )
            cases = [case for case in cases if case_matches_requested_ids(case, set(wanted))]
        return PreparedRun(cases=cases, artifacts={})

    # -- optional overridable pipeline -----------------------------------------

    def run_pipeline(self, case: dict[str, Any], topology: Any) -> dict[str, Any]:
        """Run one attempt of *case* with the same contract as a full run.

        Setup, verify, steps, evaluate and teardown, without retry, hooks or files.
        """
        from testpilot.core.execution_engine import ExecutionEngine

        return ExecutionEngine(topology).run_single_attempt(self, case)
