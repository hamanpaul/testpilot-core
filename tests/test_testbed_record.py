"""The run record names the testbed file that was read, and only the values a plugin lists (#35)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from testpilot.core.orchestrator import Orchestrator
from testpilot.core.plugin_base import PluginBase
from testpilot.core.plugin_loader import PluginLoader
from testpilot.core.testbed_bootstrap import staged_marker


@pytest.fixture
def bench(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    (tmp_path / "configs").mkdir()

    def start(plugin_name="demo", keys=(), template=None, chosen=None):
        folder = tmp_path / plugin_name
        folder.mkdir(exist_ok=True)
        if template is not None:
            (folder / "testbed.yaml.example").write_text(template)

        class Plugin(PluginBase):
            api_version = "2.0"
            name = plugin_name
            plugin_root = folder
            testbed_report_keys = keys

            def discover_cases(self):
                return [{"id": "a", "name": "a", "steps": [{"id": "s", "command": "x"}], "pass_criteria": ["x"]}]

            def execute_step(self, case, step, topology):
                return {"success": True, "output": ""}

            def evaluate(self, case, results):
                return True

        plugin = Plugin()
        monkeypatch.setattr(PluginLoader, "load", lambda self, _name: plugin)
        payload = Orchestrator(project_root=tmp_path, config_path=chosen).run(plugin_name)
        text = (Path(payload["artifact_dir"]) / "run.json").read_text(encoding="utf-8")
        return json.loads(text)["testbed"], text

    start.file = tmp_path / "configs" / "testbed.yaml"
    return start


def test_run_record_names_the_testbed(bench):
    template = "testbed: {site: lab}\n"
    record, _ = bench(template=template, keys=("testbed.site",))
    assert (record["path"], record["staged_for"]) == ("configs/testbed.yaml", "demo")
    assert (record["differs_from_template"], record["fields"]) == (False, {"testbed.site": "lab"})
    bench.file.write_text(staged_marker("demo") + "testbed: {site: office}\n")
    edited, _ = bench(template=template, keys=("testbed.site",))
    assert (edited["differs_from_template"], edited["fields"]) == (True, {"testbed.site": "office"})
    assert edited["sha256"] != record["sha256"]


def test_operator_owned_file_is_used_and_named(bench):
    bench.file.write_text("testbed: {site: own}\n")
    record, _ = bench(keys=("testbed.site",))
    assert (record["path"], record["staged_for"], record["fields"]) == (
        "configs/testbed.yaml", None, {"testbed.site": "own"})


def test_file_staged_for_another_plugin_is_never_read(bench):
    bench("first", template="testbed: {site: first-only}\n")
    record, text = bench("second", keys=("testbed.site",))
    assert record == {"path": None, "staged_for": None}
    assert "first-only" not in text


def test_a_file_the_caller_chose_is_used_as_it_is(bench, tmp_path):
    chosen = tmp_path / "mine.yaml"
    chosen.write_text("testbed: {site: mine}\n")
    record, _ = bench(template="testbed: {site: lab}\n", keys=("testbed.site",), chosen=chosen)
    assert (record["path"], record["fields"]) == ("mine.yaml", {"testbed.site": "mine"})
    assert not bench.file.exists()


def test_only_listed_values_are_copied(bench):
    record, text = bench(template="testbed: {site: lab, password: hunter2}\n", keys=("testbed.site", "testbed.rack"))
    assert record["fields"] == {"testbed.site": "lab", "testbed.rack": "<not set>"}
    assert "hunter2" not in text and "password" not in text
