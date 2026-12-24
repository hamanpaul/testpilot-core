from pathlib import Path
from typing import Any

import pytest

from testpilot.api import PluginBase
from testpilot.core.orchestrator import Orchestrator
from testpilot.core.plugin_loader import PluginLoader


class _Runner:
    """Runs every case through core and returns something core must not trust."""

    def __init__(self, payload: Any) -> None:
        self.payload = payload

    def run(self, context: Any) -> Any:
        for case in context.cases:
            context.run_case(case)
        return self.payload


def _run(tmp_path: Path, payload: Any) -> dict[str, Any]:
    class Plugin(PluginBase):
        api_version = "2.0"
        name = "fake"
        cases_dir = tmp_path

        def discover_cases(self) -> list[dict[str, Any]]:
            return [{"id": "D001", "steps": [{"id": "s1"}]}]

        def execute_step(self, case: Any, step: Any, topology: Any) -> dict[str, Any]:
            return {"success": True}

        def evaluate(self, case: Any, results: Any) -> bool:
            return True

        def create_runner(self) -> _Runner:
            return _Runner(payload)

    class _EntryPoint:
        name = "fake"
        group = "testpilot.plugins"

        def load(self) -> type[PluginBase]:
            return Plugin

    orchestrator = Orchestrator(project_root=tmp_path, plugins_dir=tmp_path / "plugins")
    orchestrator.loader = PluginLoader.from_entry_points([_EntryPoint()])
    return orchestrator.run("fake")


def test_custom_runner_has_the_same_core_cost_report(tmp_path: Path) -> None:
    payload = _run(tmp_path, None)

    assert payload["core_cost_report"]["status"] == "complete"
    assert payload["core_cost_report"]["analysis_status"] == "unavailable"


@pytest.mark.parametrize("payload", [["raw", "payload"], {"overall": "FAIL"}, None])
def test_custom_runner_return_value_is_ignored(tmp_path: Path, payload: Any) -> None:
    result = _run(tmp_path, payload)

    assert result["overall"] == "PASS"
    assert [row["case_id"] for row in result["results"]] == ["D001"]
