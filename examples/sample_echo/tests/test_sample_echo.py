import json

import click
from click.testing import CliRunner
import pytest

from testpilot.api import CliRegistrar
from testpilot_sample_echo.plugin import HtmlReportPlugin, Plugin


def test_plugin_contract_shape():
    plugin = Plugin()
    assert plugin.name == "sample_echo"
    assert plugin.api_version == "2.0"


def test_discovers_exactly_one_case():
    assert [case["id"] for case in Plugin().discover_cases()] == ["echo-hello"]


def test_run_pipeline_yields_pass():
    plugin = Plugin()
    outcome = plugin.run_pipeline(plugin.discover_cases()[0], topology=None)
    assert outcome["verdict"] is True


def test_missing_text_fails_with_a_reason(run):
    plugin = Plugin()
    plugin.discover_cases = lambda: [
        {"id": "x", "name": "x", "steps": [{"id": "s", "command": "echo one"}], "pass_criteria": ["two"]}
    ]
    row = run(plugin)["results"][0]
    assert (row["result"], row["result_type"]) == ("Fail", "FailTest")
    assert row["comment"].startswith("not in the output: two")


def test_default_report_is_a_markdown_table(run):
    result = run(Plugin())
    assert result["overall"] == "PASS"
    report = (result["folder"] / "report.md").read_text(encoding="utf-8")
    assert "| Case ID | Duration | Round | Result | Result type |" in report
    assert "| echo-hello | 0.0 s | 1 | Pass | — |" in report


def test_own_template_replaces_the_default_report(run):
    result = run(HtmlReportPlugin())
    report = (result["folder"] / "report.html").read_text(encoding="utf-8")
    assert "<h1>sample_echo_html: PASS (ok)</h1>" in report
    assert "<td>echo-hello</td><td>echo</td>" in report and "no hardware" in report
    assert not (result["folder"] / "report.md").exists()
    assert "report_error" not in json.loads((result["folder"] / "run.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("plugin, commands", [(Plugin, {"sample-echo-greet"}), (HtmlReportPlugin, set())])
def test_only_one_plugin_registers_the_command(plugin, commands):
    root = click.Group()
    plugin().register_cli(CliRegistrar(root))
    assert set(root.commands) == commands


def test_register_cli_greet_command():
    root = click.Group()
    Plugin().register_cli(CliRegistrar(root))
    result = CliRunner().invoke(root, ["sample-echo-greet", "--name", "X"])
    assert result.exit_code == 0
    assert result.output == "hello X\n"
