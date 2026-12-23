"""Tests for run_loop payload carrying agent_session_degraded (#16).

The core run loop must project the orchestrator's run-level
``agent_session_degraded`` status into the report payload so the SDK session
foundation failure is loud (not silent) all the way out to the run result.

These tests drive ``run_loop.run`` with a hermetic stub orchestrator + fake
plugin/reporter (no real run backend / serialwrap) so they stay hardware-free.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from testpilot.core import run_loop
from testpilot.core.execution_engine import RetryResult
from testpilot.core.prepared_run import PreparedRun
from testpilot.core.usage_ledger import UsageLedger


class _FakeReporter:
    def build_reports(self, run_result: Any) -> dict[str, Any]:
        return {
            "status": "ok",
            "cases_count": run_result.cases_count,
        }


class _FakePlugin:
    version = "0.1.0"
    name = "fake"

    def __init__(
        self,
        captured_version: Any = None,
        *,
        capture_exception: Exception | None = None,
        events: list[str] | None = None,
        cases: list[dict[str, Any]] | None = None,
    ) -> None:
        self.captured_version = captured_version
        self.capture_exception = capture_exception
        self.capture_calls = 0
        self.events = events
        self.cases = list(cases or [])
        self.bound_project_root: Path | None = None
        self.project_root_at_prepare: Path | None = None

    def bind_project_root(self, project_root: Path | str | None) -> None:
        self.bound_project_root = Path(project_root) if project_root is not None else None

    def prepare_run(self, case_ids: Any) -> PreparedRun:
        self.project_root_at_prepare = self.bound_project_root
        return PreparedRun(cases=self.cases, artifacts={})

    def execution_policy(self, case: Any) -> dict[str, Any]:
        return {}

    def capture_dut_firmware_version(self, config: Any, cases: Any) -> Any:
        del config, cases
        self.capture_calls += 1
        if self.events is not None:
            self.events.append("capture_version_manifest")
        if self.capture_exception is not None:
            raise self.capture_exception
        return self.captured_version

    def create_reporter(self) -> _FakeReporter:
        return _FakeReporter()


class _FakeLoader:
    def __init__(self, plugin: _FakePlugin) -> None:
        self._plugin = plugin

    def load(self, name: str) -> _FakePlugin:
        return self._plugin


class _FakeRunBackend:
    def mark_position(self, handle: Any) -> int | None:
        return None


class _FakeRunnerSelector:
    def load_agent_config(self, plugin_name: str, *, plugin: Any) -> dict[str, Any]:
        return {}

    def build_execution_policy(self, agent_config: dict[str, Any]) -> dict[str, Any]:
        return {"mode": "sequential", "max_concurrency": 1}

    def select_case_runner(
        self,
        *,
        plugin_name: str,
        case: dict[str, Any],
        agent_config: dict[str, Any],
    ) -> tuple[dict[str, str], dict[str, str]]:
        del plugin_name, case, agent_config
        return {"cli_agent": "fake", "model": "fake", "effort": "low"}, {
            "selected": "fake"
        }


class _FakeExecutionEngine:
    def execute_with_retry(self, **kwargs: Any) -> RetryResult:
        del kwargs
        return RetryResult(
            verdict=True,
            comment="",
            commands=[],
            outputs=[],
            attempts=[{"verdict": True}],
            attempts_used=1,
            max_attempts=1,
            failure_snapshot={},
        )


class _StubOrchestrator:
    """Minimal orchestrator surface exercised by run_loop.run."""

    def __init__(
        self,
        plugins_dir: Path,
        degraded: dict[str, Any],
        *,
        plugin: _FakePlugin | None = None,
        events: list[str] | None = None,
    ) -> None:
        self.plugins_dir = plugins_dir
        self.root = plugins_dir.parent
        self.config = {}
        self.loader = _FakeLoader(plugin or _FakePlugin())
        self.run_backend = _FakeRunBackend()
        self.runner_selector = _FakeRunnerSelector()
        self.execution_engine = _FakeExecutionEngine()
        self.run_handle = None
        self.agent_session_degraded = degraded
        self.events = events
        self.usage_ledger = UsageLedger()

    def _analyze_run(self, *, run_result: Any, metrics: dict[str, Any], direct_usage: Any) -> Any:
        del run_result, metrics, direct_usage
        if self.events is not None:
            self.events.append("run_analysis")
        return type("Analysis", (), {"to_dict": lambda _self: {"status": "skipped_no_cases"}})()

    def _start_run_capture(self, run_id: str) -> Path | None:
        del run_id
        if self.events is not None:
            self.events.append("start_run_capture")
        return None

    def _stop_run_capture(self) -> None:
        return None

    def _build_execution_engine(self, **kwargs: Any) -> None:
        del kwargs
        return None

    def _export_run_logs(self, **kwargs: Any) -> dict[str, str]:
        return {}


def test_run_payload_carries_agent_session_degraded(tmp_path: Path) -> None:
    orch = _StubOrchestrator(tmp_path, {"degraded": False, "reason": ""})
    payload = run_loop.run(orch, "fake", None, None)
    assert payload["agent_session_degraded"] == {"degraded": False, "reason": ""}
    assert payload["tier2_remediation"] == {
        "agent_recovered_case_ids": [],
        "audit": [],
    }


def test_run_loop_binds_orchestrator_project_root_before_prepare_run(tmp_path: Path) -> None:
    plugin = _FakePlugin()
    project_root = tmp_path / "operator-project"
    orch = _StubOrchestrator(
        project_root / "plugins",
        {"degraded": False, "reason": ""},
        plugin=plugin,
    )

    run_loop.run(orch, "fake", None, None)

    assert plugin.bound_project_root == project_root
    assert plugin.project_root_at_prepare == project_root


def test_run_payload_degraded_true_when_sessions_fail(tmp_path: Path) -> None:
    # session foundation 在 run 中失敗後 orchestrator.agent_session_degraded 被標記；
    # payload 必須原樣攜出。
    orch = _StubOrchestrator(tmp_path, {"degraded": True, "reason": "boom"})
    payload = run_loop.run(orch, "fake", None, None)
    assert payload["agent_session_degraded"]["degraded"] is True
    assert "boom" in payload["agent_session_degraded"]["reason"]
