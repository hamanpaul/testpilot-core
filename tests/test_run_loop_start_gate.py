from __future__ import annotations
from types import SimpleNamespace
from typing import Any
from testpilot.core import run_loop
from testpilot.core.prepared_run import PreparedRun
from testpilot.core.plugin_base import IncompatiblePluginError, PluginBase
from testpilot.core.plugin_loader import PluginLoader

def test_api_15_host_rejects_api_16_plugin_before_instantiation_or_prepare(
    monkeypatch: Any,
) -> None:
    import testpilot.api

    events: list[str] = []

    class _EntryPoint:
        name = "hybrid"

        def load(self) -> type[Any]:
            events.append("entry_point_load")
            return _Api16Plugin

    class _Api16Plugin(PluginBase):
        api_version = "1.6"

        def __init__(self) -> None:
            events.append("plugin_init")

        @property
        def name(self) -> str:
            return "hybrid"

        def discover_cases(self) -> list[dict[str, Any]]:
            return []

        def execute_step(self, case: dict[str, Any], step: dict[str, Any], topology: Any) -> dict[str, Any]:
            del case, step, topology
            events.append("execute_step")
            return {}

        def evaluate(self, case: dict[str, Any], results: dict[str, Any]) -> bool:
            del case, results
            return True

        def prepare_run(self, case_ids: Any) -> PreparedRun:
            del case_ids
            events.append("prepare_run")
            return PreparedRun(cases=[])

    monkeypatch.setattr(testpilot.api, "API_VERSION", "1.5")
    loader = PluginLoader.from_entry_points([_EntryPoint()])

    try:
        run_loop.run(SimpleNamespace(loader=loader), "hybrid", ["D001"], None)
    except IncompatiblePluginError as exc:
        assert "requested SDK API version 1.6" in str(exc)
    else:
        raise AssertionError("API 1.5 host accepted an API 1.6 plugin")

    assert events == ["entry_point_load"]
