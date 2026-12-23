"""Smallest useful TestPilot plugin: no hardware, no runner, no report code.

``sample_echo`` gets core's own Markdown report. ``sample_echo_html`` runs the same
cases and lets core fill the template ``report.html``.
"""
from __future__ import annotations

from typing import Any

import click

from testpilot.api import PluginBase, fail, load_cases_dir


def echo(command: str) -> tuple[bool, str]:
    """Stand-in for a real device: it knows one command."""
    word, _, text = command.partition(" ")
    return word == "echo", text


class Plugin(PluginBase):
    api_version = "2.0"

    @property
    def name(self) -> str:
        return "sample_echo"

    def discover_cases(self) -> list[dict[str, Any]]:
        return load_cases_dir(self.cases_dir)

    def execute_step(self, case: dict[str, Any], step: dict[str, Any], topology: Any) -> dict[str, Any]:
        done, text = echo(step["command"])
        return {"success": done, "output": text}

    def evaluate(self, case: dict[str, Any], results: dict[str, Any]) -> bool:
        output = "\n".join(step["output"] for step in results["steps"].values())
        missing = [text for text in case["pass_criteria"] if text not in output]
        if missing:
            return fail(case, "FailTest", f"not in the output: {', '.join(missing)}")
        return True

    def register_cli(self, registrar: Any) -> None:
        @click.command("sample-echo-greet")
        @click.option("--name", default="world", help="Name to greet.")
        def greet(name: str) -> None:
            """Echo a greeting (shows how a plugin adds its own command)."""
            click.echo(echo(f"echo hello {name}")[1])

        registrar.add_command(greet)


class HtmlReportPlugin(Plugin):
    """The same plugin with its own report template."""

    @property
    def name(self) -> str:
        return "sample_echo_html"

    def report_template(self):
        return self.plugin_root / "report.html"

    def report_fields(self, row: dict[str, Any] | None) -> dict[str, Any]:
        # None: values for the whole run. Otherwise: values for one row.
        return {"note": "no hardware"} if row is None else {"kind": row["case_id"].partition("-")[0]}

    def register_cli(self, registrar: Any) -> None:
        """Only ``sample_echo`` adds the command: a name may exist once."""
