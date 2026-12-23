from __future__ import annotations

from pathlib import Path
from typing import Any


from testpilot.core.orchestrator import Orchestrator
from testpilot.core.prepared_run import PreparedRun


class _Reporter:
    def build_reports(self, run_result: Any) -> dict[str, Any]:
        return {
            "status": "ok",
            "cases_count": run_result.cases_count,
        }


class _Plugin:
    name = "fake"
    version = "0.1.0"

    def prepare_run(self, case_ids: Any) -> PreparedRun:
        del case_ids
        return PreparedRun(
            cases=[
                {
                    "id": "D001",
                    "steps": [{"id": "step-1", "command": "probe"}],
                    "pass_criteria": ["probe succeeds"],
                    "source": {"row": 1},
                }
            ]
        )

    def execution_policy(self, case: Any) -> dict[str, Any]:
        del case
        return {"mode": "sequential", "max_concurrency": 1}

    def setup_env(self, case: dict[str, Any], *, topology: Any) -> bool:
        del case, topology
        return True

    def verify_env(self, case: dict[str, Any], *, topology: Any) -> bool:
        del case, topology
        return True

    def execute_step(
        self,
        case: dict[str, Any],
        step: dict[str, Any],
        *,
        topology: Any,
    ) -> dict[str, Any]:
        del case, topology
        return {"success": True, "command": step["command"], "output": "ok"}

    def evaluate(self, case: dict[str, Any], results: dict[str, Any]) -> bool:
        del case, results
        return True

    def teardown(self, case: dict[str, Any], *, topology: Any) -> None:
        del case, topology

    def create_reporter(self) -> _Reporter:
        return _Reporter()


class _Loader:
    def __init__(self, plugin: _Plugin) -> None:
        self.plugin = plugin

    def load(self, name: str) -> _Plugin:
        del name
        return self.plugin


def test_orchestrator_binds_project_root_before_custom_runner_dispatch(
    tmp_path: Path,
) -> None:
    class RootBoundPlugin(_Plugin):
        bound_project_root: Path | None = None

        def bind_project_root(self, project_root: Path | str | None) -> None:
            self.bound_project_root = Path(project_root) if project_root is not None else None

        def create_runner(self) -> Any:
            plugin = self

            class Runner:
                def run(self, *args: Any) -> dict[str, Any]:
                    del args
                    assert plugin.bound_project_root == tmp_path
                    return {"status": "ok"}

            return Runner()

    plugin = RootBoundPlugin()
    orchestrator = Orchestrator(
        project_root=tmp_path,
    )
    orchestrator.loader = _Loader(plugin)  # type: ignore[assignment]

    payload = orchestrator.run("fake")

    assert plugin.bound_project_root == tmp_path
    assert payload["status"] == "ok"
