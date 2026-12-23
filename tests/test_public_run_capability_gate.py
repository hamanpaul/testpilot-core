from __future__ import annotations
from pathlib import Path
from typing import Any
from testpilot.core.orchestrator import Orchestrator
from testpilot.core.plugin_base import PluginBase
from testpilot.core.plugin_loader import PluginLoader
from testpilot.core.prepared_run import PreparedRun


_CASE = {
    "id": "D001",
    "source": {"row": 1},
    "steps": [{"id": "step1", "command": "synthetic target command"}],
    "pass_criteria": ["synthetic success"],
}

class _EntryPoint:
    name = "strict"

    def __init__(self, plugin_type: type[PluginBase], events: list[str]) -> None:
        self.plugin_type = plugin_type
        self.events = events

    def load(self) -> type[PluginBase]:
        self.events.append("entry_point_load")
        return self.plugin_type

class _Reporter:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def build_reports(self, run_result: Any) -> dict[str, Any]:
        self.events.append("build_reports")
        return {
            "status": "ok",
            "cases_count": run_result.cases_count,
            "case_rows": [record.case_id for record in run_result.cases],
            "artifacts": dict(run_result.artifacts),
        }

class _CustomRunner:
    def __init__(self, plugin: PluginBase, events: list[str]) -> None:
        self.plugin = plugin
        self.events = events

    def run(self, context: Any) -> None:
        self.events.append("custom_runner_run")
        for case in context.cases:
            context.run_case(case)


def _plugin_type(
    events: list[str],
    *,
    custom_runner: bool = False,
    capabilities: Any = frozenset(),
) -> type[PluginBase]:
    class Plugin(PluginBase):
        api_version = "2.0"
        required_run_capabilities = capabilities

        def __init__(self) -> None:
            events.append("plugin_init")

        @property
        def name(self) -> str:
            return "strict"

        def discover_cases(self) -> list[dict[str, Any]]:
            events.append("discover_cases")
            return [dict(_CASE)]

        def bind_project_root(self, project_root: Path | str | None) -> None:
            del project_root
            events.append("bind_project_root")

        def prepare_run(self, case_ids: Any) -> PreparedRun:
            events.append("prepare_run")
            cases = [dict(_CASE)]
            if case_ids:
                cases = [case for case in cases if case["id"] in case_ids]
            return PreparedRun(cases=cases)


        def capture_dut_firmware_version(
            self,
            config: Any,
            cases: list[dict[str, Any]],
        ) -> dict[str, str]:
            del config, cases
            events.append("capture_dut_firmware_version")
            return {"git": "synthetic-fw"}

        def execution_policy(self, case: dict[str, Any]) -> dict[str, Any]:
            del case
            return {"mode": "sequential", "max_concurrency": 1}

        def create_reporter(self) -> _Reporter:
            events.append("create_reporter")
            return _Reporter(events)

        def setup_env(self, case: dict[str, Any], topology: Any) -> bool:
            del case, topology
            events.append("setup_env")
            return True

        def verify_env(self, case: dict[str, Any], topology: Any) -> bool:
            del case, topology
            events.append("verify_env")
            return True

        def execute_step(
            self,
            case: dict[str, Any],
            step: dict[str, Any],
            topology: Any,
        ) -> dict[str, Any]:
            del case, step, topology
            events.append("execute_step")
            return {"success": True, "output": "synthetic success"}

        def evaluate(self, case: dict[str, Any], results: dict[str, Any]) -> bool:
            del case, results
            events.append("evaluate")
            return True

        def teardown(self, case: dict[str, Any], topology: Any) -> None:
            del case, topology
            events.append("teardown")
            return None

    if custom_runner:
        def create_runner(self: Plugin) -> _CustomRunner:
            events.append("create_runner")
            return _CustomRunner(self, events)

        Plugin.create_runner = create_runner
    Plugin.required_run_capabilities = capabilities
    return Plugin

def _make_orchestrator(
    tmp_path: Path,
    plugin_type: type[PluginBase],
    events: list[str],
) -> Orchestrator:
    config_path = tmp_path / "testbed.yaml"
    config_path.write_text(
        "testbed:\n"
        "  devices:\n"
        "    dut:\n"
        "      selector: COM0\n"
        "      expected_device_by_id: /dev/fake-dut\n"
        "      profile: generic-console\n",
        encoding="utf-8",
    )
    orchestrator = Orchestrator(
        project_root=tmp_path,
        plugins_dir=tmp_path / "plugins",
        config_path=config_path,
    )
    orchestrator.loader = PluginLoader.from_entry_points(
        [_EntryPoint(plugin_type, events)]
    )
    return orchestrator

def test_legacy_custom_runner_and_direct_pipeline_keep_existing_behavior(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    plugin_type = _plugin_type(
        events,
        custom_runner=True,
        capabilities=frozenset(),
    )
    orchestrator = _make_orchestrator(tmp_path, plugin_type, events)

    payload = orchestrator.run("strict", ["D001"])

    assert payload["overall"] == "PASS"
    assert [(row["case_id"], row["result"]) for row in payload["results"]] == [("D001", "Pass")]
    assert events.index("bind_project_root") < events.index("create_runner")
    assert events.index("create_runner") < events.index("custom_runner_run")

    legacy_events: list[str] = []
    legacy_plugin = _plugin_type(legacy_events, capabilities=frozenset())()
    result = legacy_plugin.run_pipeline(dict(_CASE), topology={})
    assert result["verdict"] is True
    assert legacy_events == [
        "plugin_init",
        "setup_env",
        "verify_env",
        "execute_step",
        "evaluate",
        "teardown",
    ]