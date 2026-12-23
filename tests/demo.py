"""A plugin made of plain functions, and one call that runs it with the real orchestrator."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from testpilot.api import PluginBase
from testpilot.core.orchestrator import Orchestrator

_DEFAULTS: dict[str, Any] = {
    "setup_env": True, "verify_env": True, "execute_step": {"success": True, "output": "o"},
    "evaluate": True, "teardown": None,
}


def case(case_id: Any, *step_ids: str, **fields: Any) -> dict[str, Any]:
    steps = [{"id": step_id, "command": "x"} for step_id in step_ids or ("s",)]
    return {"id": case_id, "steps": steps, **fields}


def make_plugin(
    folder: Path, cases: list[dict[str, Any]] | None = None, *, runner: Callable[[Any], Any] | None = None, **hooks: Any
) -> Any:
    """Build a plugin. A hook is a function of (case, *rest) or a fixed value; every call is noted in ``calls``."""
    calls: list[str] = []
    listed = [case("A"), case("B")] if cases is None else cases

    def hook(name: str) -> Callable[..., Any]:
        given = hooks.pop(name, _DEFAULTS[name])

        def call(_self: Any, runtime_case: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
            calls.append(f"{name}:{runtime_case['id']}")
            return given(runtime_case, *args, *kwargs.values()) if callable(given) else given

        return call

    body: dict[str, Any] = {
        "api_version": "2.0", "name": "demo", "plugin_root": folder, "calls": calls,
        "discover_cases": lambda _self: listed, **{name: hook(name) for name in _DEFAULTS},
    }
    if runner is not None:
        body["create_runner"] = lambda _self: SimpleNamespace(run=runner)
    return type("Demo", (PluginBase,), {**body, **hooks})()


def run(plugin: Any, root: Path, case_ids: list[str] | None = None, **options: Any) -> dict[str, Any]:
    """Run *plugin* and return the result core gives to its caller."""
    orchestrator = Orchestrator(project_root=root)
    orchestrator.loader = SimpleNamespace(load=lambda _name: plugin, distribution_of=lambda _name: None)
    return orchestrator.run("demo", case_ids, **options)


def only_run(root: Path) -> Path:
    """The folder of the only run below *root*."""
    (folder,) = (root / "plugins" / "demo" / "reports").iterdir()
    return folder


def stored(folder: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """run.json and the rows of results.jsonl, as they are on disk."""
    lines = (folder / "results.jsonl").read_text(encoding="utf-8").splitlines()
    return json.loads((folder / "run.json").read_text(encoding="utf-8")), [json.loads(line) for line in lines]
