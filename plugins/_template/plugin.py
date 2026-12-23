"""A new plugin starts here: copy this folder and replace every part marked TODO."""

from __future__ import annotations

from typing import Any

from testpilot.api import PluginBase, fail, load_cases_dir


class Plugin(PluginBase):
    api_version = "2.0"

    @property
    def name(self) -> str:
        return "template"  # TODO: the entry-point name from pyproject.toml

    def discover_cases(self) -> list[dict[str, Any]]:
        return load_cases_dir(self.cases_dir)

    def execute_step(self, case: dict[str, Any], step: dict[str, Any], topology: Any) -> dict[str, Any]:
        # TODO: run step["command"] on your target and return its output. A time-out is never a
        # success. When you cannot tell whether the command took effect, add "outcome": "unknown".
        fail(case, "FailConfig", "the template does not drive a target yet")
        return {"success": False, "output": ""}

    def evaluate(self, case: dict[str, Any], results: dict[str, Any]) -> bool:
        output = "\n".join(step["output"] for step in results["steps"].values())
        return all(text in output for text in case["pass_criteria"])
