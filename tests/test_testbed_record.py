"""The run record names the testbed file that was read, and only the values a plugin lists (#35)."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from testpilot.cli_support import get_orchestrator
from testpilot.core.api_entry import run_one_case
from testpilot.core.orchestrator import Orchestrator
from testpilot.core.plugin_base import PluginBase
from testpilot.core.plugin_loader import PluginLoader
from testpilot.core.testbed_bootstrap import staged_marker
from testpilot.core.testbed_config import TestbedConfig
from tests.demo import case, make_plugin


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


def test_a_file_the_caller_chose_is_used_as_it_is(bench, tmp_path_factory):
    chosen = tmp_path_factory.mktemp("elsewhere") / "mine.yaml"
    chosen.write_text("testbed: {site: mine}\n")
    record, text = bench(template="testbed: {site: lab}\n", keys=("testbed.site",), chosen=chosen)
    assert (record["path"], record["fields"]) == ("mine.yaml", {"testbed.site": "mine"})
    assert str(chosen.parent) not in text
    assert not bench.file.exists()


@pytest.mark.parametrize("chosen, warned", [("typo.yaml", True), (None, False)])
def test_only_a_missing_file_that_was_asked_for_is_a_warning(bench, tmp_path, caplog, chosen, warned):
    record, _ = bench(chosen=chosen and tmp_path / chosen)
    assert record == {"path": None, "staged_for": None}
    assert [entry.levelno for entry in caplog.records if "testbed" in entry.message] == [logging.WARNING] * warned
    assert (f"testbed file not found: {tmp_path / 'typo.yaml'}" in caplog.text) is warned


def test_only_listed_values_are_copied(bench):
    record, text = bench(template="testbed: {site: lab, password: hunter2}\n", keys=("testbed.site", "testbed.rack"))
    assert record["fields"] == {"testbed.site": "lab", "testbed.rack": "<not set>"}
    assert "hunter2" not in text and "password" not in text


def test_nothing_is_copied_when_the_plugin_lists_nothing(bench):
    record, text = bench(template="testbed: {site: lab, password: hunter2}\n")
    assert record["fields"] == {} and "hunter2" not in text


def test_a_date_is_copied_as_text(bench):
    record, _ = bench(template="testbed: {built: 2026-12-24, at: 2026-12-24 08:30:00}\n", keys=("testbed.built", "testbed.at"))
    assert record["fields"] == {"testbed.built": "2026-12-24", "testbed.at": "2026-12-24T08:30:00"}


@pytest.fixture
def two(tmp_path, monkeypatch):
    """Two registered plugins, each with its own template; ``bound`` holds what each one was given last."""
    def bind(plugin, topology):
        two.bound[plugin.name] = topology.raw

    two = SimpleNamespace(root=tmp_path, bound={}, file=tmp_path / "configs" / "testbed.yaml")
    for name in ("first", "second"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "testbed.yaml.example").write_text(f"site: {name}\n")
        monkeypatch.setitem(PluginLoader._overrides, name, make_plugin(folder, [case("A")], name=name, bind_testbed_config=bind))
    return two


def test_every_plugin_of_one_orchestrator_gets_its_own_testbed(two):
    orchestrator = Orchestrator(project_root=two.root)
    for name in ("first", "second", "first"):
        assert orchestrator.run(name)["overall"] == "PASS"
        assert two.bound[name] == {"site": name}


def test_a_plugin_command_gets_the_testbed_of_its_plugin(two):
    context = SimpleNamespace(obj={"root": two.root})
    assert get_orchestrator(context, "first").config.raw == {"site": "first"}
    (two.root / "second" / "testbed.yaml.example").unlink()
    orchestrator = get_orchestrator(context, "second")
    assert orchestrator.config.raw == {}
    orchestrator.run("first")
    assert two.bound["first"] == {"site": "first"}


@pytest.mark.parametrize("start", [
    lambda root: get_orchestrator(SimpleNamespace(obj={"root": root}), "first"),
    lambda root: run_one_case("first", "A", repo_root=root),
    lambda root: Orchestrator(project_root=root).run("first"),
], ids=["command line", "run_one_case", "orchestrator"])
def test_the_operators_own_file_is_kept_before_a_template_is_staged(two, caplog, start):
    two.file.parent.mkdir()
    two.file.write_text("password: hunter2\n")
    start(two.root)
    assert TestbedConfig(two.file).raw == {"site": "first"}
    assert two.file.with_name("testbed.yaml.bak").read_text() == "password: hunter2\n"
    assert "it is kept as testbed.yaml.bak" in caplog.text


def test_a_broken_testbed_is_reported_without_its_content(tmp_path):
    (tmp_path / "bad.yaml").write_text("testbed:\n  password: hunter2: x\n")
    with pytest.raises(Exception, match="line 2") as raised:
        TestbedConfig(tmp_path / "bad.yaml")
    assert "hunter2" not in str(raised.value)


@pytest.mark.parametrize("text", ["", "testbed:\n", "testbed:\n  variables:\n", "- a list\n"])
def test_a_testbed_without_values_is_an_empty_one(tmp_path, text):
    (tmp_path / "t.yaml").write_text(text)
    config = TestbedConfig(tmp_path / "t.yaml")
    assert (config.name, config.devices, config.variables) == ("unnamed", {}, {})


def test_a_testbed_gives_devices_and_fills_in_variables(tmp_path, caplog):
    (tmp_path / "t.yaml").write_text("testbed: {name: lab, devices: {box: {port: 5}}, variables: {HOST: 7}}\n")
    config = TestbedConfig(tmp_path / "t.yaml")
    assert (config.name, config.get_device("box"), config.variables) == ("lab", {"port": 5}, {"HOST": "7"})
    with pytest.raises(KeyError, match="device not found: other"):
        config.get_device("other")
    assert config.resolve("ping {{ HOST }} {{USER}}") == "ping 7 {{USER}}"
    assert "unresolved variable: {{USER}}" in caplog.text
