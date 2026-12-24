"""What the author of a plugin is told when it cannot be loaded, by name and by path."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import click
from click.testing import CliRunner
import pytest

from testpilot.api import load_cases_dir
from testpilot.cli import main
from testpilot.cli_support import load_registered_plugin
from testpilot.core.plugin_loader import PluginLoader
from testpilot.core.plugin_project import PluginProjectError, load_plugin_project
from tests.demo import case, make_plugin

BODY = '''
from testpilot.api import PluginBase

class Plugin(PluginBase):
    api_version = "2.0"
    name = "demo"

    def discover_cases(self):
        return []

    def execute_step(self, case, step, topology):
        return {"success": True}

    def evaluate(self, case, results):
        return True
'''
KEEP = "keep testpilot-core<1.0 for this plugin, or migrate it to SDK API 2.0 (run 'testpilot skill' to find migration-2.0.md)"


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Write a plugin project; its modules leave this process after the test."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    modules = set(sys.modules)

    def write(body=BODY, target="demo_mod:Plugin", folder="project", file="demo_mod.py"):
        root = tmp_path / folder
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_text(body)
        (root / "pyproject.toml").write_text(f'[project.entry-points."testpilot.plugins"]\ndemo = {target!r}\n')
        return root

    yield write
    for name in set(sys.modules) - modules:
        del sys.modules[name]


@pytest.fixture(params=["by name", "by path"])
def message(request, project, monkeypatch):
    """Load a plugin the way a person does, and return the error with its exit code."""
    def load(body):
        root = project(body)
        if request.param == "by path":
            result = CliRunner().invoke(main, [str(root)])
            return result.exit_code, result.output
        sys.path.insert(0, str(root))
        entry = SimpleNamespace(name="demo", load=lambda: __import__("demo_mod").Plugin)
        monkeypatch.setattr(PluginLoader, "for_entry_points", lambda: PluginLoader.from_entry_points([entry]))
        with pytest.raises(click.UsageError) as raised:
            load_registered_plugin("demo")
        return raised.value.exit_code, str(raised.value)

    return load


@pytest.mark.parametrize("version, text", [
    ("1.7", f"plugin 'demo' requested SDK API version 1.7, but testpilot provides SDK API version 2.0; {KEEP}"),
    ("2.1", "plugin 'demo' requested SDK API version 2.1, but testpilot provides SDK API version 2.0; upgrade testpilot-core"),
])
def test_a_version_that_does_not_fit_says_what_to_do(message, version, text):
    code, output = message(BODY.replace('"2.0"', f'"{version}"'))
    assert code == 2 and output.strip().endswith(text)


@pytest.mark.parametrize("line", ["from testpilot.api import StubTransport", "import testpilot.transport.factory"])
def test_a_name_that_sdk_2_removed_gets_the_migration_text(message, line):
    code, output = message(f"{line}\n{BODY}")
    assert code == 2 and output.strip().endswith(f"; {KEEP}")
    assert "plugin 'demo' cannot be imported with testpilot SDK API version 2.0: " in output


@pytest.mark.parametrize("line, reason", [
    ("import a_library_core_1_brought", "No module named 'a_library_core_1_brought'"),
    ("import testpilot.api as api; api.TransportBase", "module 'testpilot.api' has no attribute 'TransportBase'"),
    ("raise RuntimeError('own fault')", "own fault"),
])
def test_any_other_import_error_keeps_its_reason_and_adds_the_hint(message, line, reason):
    code, output = message(f"{line}\n{BODY}")
    assert code == 2 and output.strip().endswith(f"{reason}; if the plugin was written for SDK 1.x, {KEEP}")


@pytest.mark.parametrize("target, body, text", [
    ("demo_mod", BODY, "invalid testpilot.plugins entry point for 'demo': 'demo_mod' (expected 'module:Attribute')"),
    ("demo_mod:Nope", BODY, "'demo_mod' does not define 'Nope' (declared by 'demo')"),
    ("demo_mod:Plugin", "class Plugin: pass", "plugin class must inherit PluginBase: <class 'demo_mod.Plugin'>"),
    ("demo_mod:Plugin", BODY + "\n    def __init__(self): raise OSError('no licence')", "no licence"),
    ("colorsys:Plugin", BODY, "which is outside the requested project"),
])
def test_a_project_that_declares_no_usable_plugin_is_refused(project, target, body, text):
    with pytest.raises(PluginProjectError) as raised:
        load_plugin_project(project(body, target))
    assert text in str(raised.value)


def test_a_path_that_is_no_project_is_refused(tmp_path):
    (tmp_path / "file").touch()
    with pytest.raises(PluginProjectError, match="not a directory"):
        load_plugin_project(tmp_path / "file")
    (tmp_path / "pyproject.toml").write_text("not = [toml")
    with pytest.raises(PluginProjectError, match="cannot parse .*pyproject.toml"):
        load_plugin_project(tmp_path)


def test_the_copy_at_the_path_wins_over_an_installed_one_without_init_file(project):
    installed = project(BODY.replace('"demo"', '"installed"'), folder="installed", file="demo_pkg/plugin.py")
    sys.path.append(str(installed))
    __import__("demo_pkg.plugin")
    root = project(BODY, "demo_pkg.plugin:Plugin", file="demo_pkg/plugin.py")
    assert load_plugin_project(root)[1].name == "demo"
    assert load_plugin_project(root)[1].name == "demo" and sys.path.count(str(root)) == 1


def test_a_second_package_comes_from_the_path_too(project):
    body = f"from demo_rules.names import NAME\n{BODY}".replace('"demo"', "NAME")
    for folder in ("installed", "checkout"):
        root = project(body, folder=folder)
        project(f"NAME = {folder!r}", folder=folder, file="demo_rules/names.py")
    (root / "json").mkdir()
    sys.path.append(str(root.parent / "installed"))
    __import__("demo_mod")
    in_use = sys.modules["json"]
    assert load_plugin_project(root)[1].name == "checkout"
    assert sys.modules["json"] is in_use


def test_an_unknown_name_is_refused():
    with pytest.raises(FileNotFoundError, match="plugin not found: nope"):
        PluginLoader.from_entry_points([]).load("nope")


def test_every_plugin_of_the_loader_is_loaded_once(tmp_path):
    entry = SimpleNamespace(name="demo", dist="the distribution", load=lambda: type(make_plugin(tmp_path)))
    loader = PluginLoader.from_entry_points([entry])
    (name, plugin), = loader.load_all().items()
    assert name == "demo" and loader.load("demo") is plugin
    assert (loader.distribution_of("demo"), loader.distribution_of("nope")) == ("the distribution", None)


def test_a_loaded_plugin_and_its_cases_are_listed_as_plain_text(tmp_path, monkeypatch):
    monkeypatch.setitem(PluginLoader._overrides, "demo", make_plugin(tmp_path, [case("A", "one", "two", name="first")]))
    result = CliRunner().invoke(main, ["--root", str(tmp_path), "list-cases", "demo"])
    assert (result.exit_code, result.output) == (0, "Cases: demo\nID  Name  Steps\nA  first  2\n")


def test_a_wrong_case_file_is_named_without_a_traceback(tmp_path, monkeypatch):
    (tmp_path / "a.yaml").write_text("id: a\n")
    plugin = make_plugin(tmp_path, discover_cases=lambda _self: load_cases_dir(tmp_path))
    monkeypatch.setitem(PluginLoader._overrides, "demo", plugin)
    result = CliRunner().invoke(main, ["--root", str(tmp_path), "list-cases", "demo"])
    assert result.exit_code == 2
    assert f"Error: 1 invalid case file(s):\n  {tmp_path / 'a.yaml'}: missing required keys" in result.output


def test_a_plugin_of_four_methods_offers_nothing_more():
    space = {}
    exec(BODY, space)
    plugin, none = space["Plugin"](), (None, None, None)
    assert (plugin.verify_install(), plugin.report_fields(None), plugin.report_template()) == ([], {}, None)
    assert plugin.request_remediation_decision(*none) is plugin.build_remediation_decision(*none) is None
    assert plugin.request_takeover(*none) is None
    assert plugin.execute_remediation(*none)["success"] is False
