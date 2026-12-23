"""``testpilot run``, ``list-plugins``, ``list-cases`` and path mode, through the real command."""

from __future__ import annotations

import asyncio
import json
import runpy
import signal
import sys
from pathlib import Path
from types import SimpleNamespace

import click
import pytest
from click.testing import CliRunner

from testpilot.api import PreparedRun, fail, get_orchestrator, run_one_case
from testpilot.cli import _register_plugins, main
from testpilot.core.plugin_loader import PluginLoader
from testpilot.core.testbed_bootstrap import staged_marker
from tests.demo import case, make_plugin, only_run, stored

SOURCE = """\
from testpilot.api import PluginBase

class Plugin(PluginBase):
    api_version = "2.0"
    name = "demo"
    def discover_cases(self): return [{"id": "A", "name": "first", "steps": [{"id": "s", "command": "x"}]}]
    def execute_step(self, case, step, topology): return {"success": True, "output": ""}
    def evaluate(self, case, results): return True
"""


@pytest.fixture
def testpilot(tmp_path):
    return lambda *args: CliRunner().invoke(main, ["--root", str(tmp_path), *args])


@pytest.fixture
def loaded(tmp_path, monkeypatch):
    """Make a plugin of plain functions the one that ``testpilot run <name>`` finds."""
    def load(cases=None, name="demo", folder=tmp_path, **hooks):
        plugin = make_plugin(folder, cases, **hooks)
        monkeypatch.setitem(PluginLoader._overrides, name, plugin)
        return plugin
    return load


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """Lay a plugin out as an installed wheel, version 1.2.3."""
    def install(source=SOURCE):
        site = tmp_path / "site"
        info = site / "tp_demo-1.2.3.dist-info"
        info.mkdir(parents=True)
        (site / "tp_demo.py").write_text(source, encoding="utf-8")
        (info / "METADATA").write_text("Metadata-Version: 2.1\nName: tp-demo\nVersion: 1.2.3\n", encoding="utf-8")
        (info / "entry_points.txt").write_text("[testpilot.plugins]\ndemo = tp_demo:Plugin\n", encoding="utf-8")
        (info / "RECORD").write_text("tp_demo.py,,\n", encoding="utf-8")
        monkeypatch.syspath_prepend(str(site))
    yield install
    sys.modules.pop("tp_demo", None)


@pytest.fixture
def project(tmp_path):
    """A plugin project folder that is not installed."""
    def write(source=SOURCE):
        folder = tmp_path / "project"
        (folder / "tp_project").mkdir(parents=True)
        (folder / "tp_project" / "__init__.py").write_text(source, encoding="utf-8")
        (folder / "pyproject.toml").write_text(
            '[project]\nname = "tp-project"\nversion = "0.1"\n'
            '[project.entry-points."testpilot.plugins"]\ndemo = "tp_project:Plugin"\n', encoding="utf-8"
        )
        return str(folder)
    path = list(sys.path)
    yield write
    sys.path[:] = path
    sys.modules.pop("tp_project", None)


def _raise(error):
    def hook(*_args):
        raise error
    return hook


def _dead_bench(runtime_case, *_args):
    return runtime_case["id"] == "A" or fail(runtime_case, "FailEnv", "no answer", abort_run=True)


@pytest.mark.parametrize("hooks, code, said", [
    ({}, 0, "demo: PASS (ok)"),
    ({"evaluate": False}, 1, "demo: FAIL (ok)"),
    ({"setup_env": _dead_bench}, 3, "demo: FAIL (aborted)"),
    ({"runner": lambda context: context.run_case(context.cases[0])}, 3, "demo: FAIL (ok)"),
    ({"cases": []}, 3, "reason: no case was selected"),
    ({"prepare_run": _raise(RuntimeError("no bench"))}, 3, "error: RuntimeError: no bench"),
    ({"execute_step": _raise(KeyboardInterrupt())}, 130, "demo: FAIL (interrupted)"),
    ({"execute_step": _raise(SystemExit(0))}, 130, "demo: FAIL (interrupted)"),
    ({"execute_step": _raise(asyncio.CancelledError())}, 130, "demo: FAIL (interrupted)"),
], ids=["passed", "failed", "aborted", "case left out", "no case", "error", "ctrl-c", "exit", "cancelled"])
def test_exit_code_of_a_run(loaded, testpilot, tmp_path, hooks, code, said):
    loaded(**hooks)
    done = testpilot("run", "demo")
    assert (done.exit_code, said in done.output) == (code, True), done.output
    assert f"results: {only_run(tmp_path)}\n" in done.output
    assert stored_status(tmp_path) != "running"


@pytest.fixture
def signals():
    """Start each test with the handlers of a fresh process and give pytest its own back."""
    before = {number: signal.signal(number, signal.SIG_DFL) for number in (signal.SIGTERM, signal.SIGHUP)}
    yield
    for number, handler in before.items():
        signal.signal(number, handler)


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_a_run_that_is_killed_or_loses_its_terminal_ends_like_ctrl_c(loaded, testpilot, tmp_path, signals, number):
    loaded(execute_step=lambda *_args: signal.raise_signal(number))
    done = testpilot("run", "demo")
    assert done.exit_code == 130, done.output
    assert stored_status(tmp_path) == "interrupted"


@pytest.mark.parametrize("second", [signal.SIGTERM, signal.SIGHUP])
def test_a_second_signal_does_not_cut_the_teardown_off(loaded, testpilot, signals, second):
    """A closed terminal and timeout(1) send two."""
    done = []
    loaded(
        execute_step=lambda *_args: signal.raise_signal(signal.SIGHUP),
        teardown=lambda *_args: signal.raise_signal(second) or done.append("outlet off"),
    )
    assert testpilot("run", "demo").exit_code == 130
    assert done == ["outlet off"]


def test_a_run_under_nohup_outlives_its_terminal(loaded, testpilot, signals):
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    loaded(execute_step=lambda *_args: {"success": signal.raise_signal(signal.SIGHUP) is None, "output": ""})
    assert testpilot("run", "demo").exit_code == 0


def test_the_tools_of_a_teardown_under_nohup_still_ignore_the_terminal(loaded, testpilot, signals):
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    seen = []
    loaded(
        execute_step=lambda *_args: signal.raise_signal(signal.SIGTERM),
        teardown=lambda *_args: seen.append(signal.getsignal(signal.SIGHUP)),
    )
    assert testpilot("run", "demo").exit_code == 130
    assert seen == [signal.SIG_IGN]


def test_an_exit_inside_a_step_never_ends_a_script_with_0(loaded, tmp_path):
    loaded(execute_step=_raise(SystemExit(0)))
    with pytest.raises(SystemExit) as done:
        run_one_case("demo", "A", repo_root=tmp_path)
    assert done.value.code == 130


def stored_status(root: Path) -> str:
    return json.loads((only_run(root) / "run.json").read_text(encoding="utf-8"))["status"]


@pytest.mark.parametrize("args, said", [
    (["demo", "--case", "nope"], "nope"),
    (["demo", "--repeat", "0"], "--repeat"),
    (["demo", "--duration", "1h-30m"], "invalid duration '1h-30m'"),
    (["nope"], "plugin not found: nope"),
    ([], "PLUGIN_NAME"),
])
def test_wrong_use_exits_with_2(loaded, testpilot, args, said):
    loaded()
    done = testpilot("run", *args)
    assert done.exit_code == 2 and said in done.output


def test_an_agents_file_that_cannot_be_used_exits_with_2(loaded, testpilot, tmp_path, monkeypatch):
    plugin = loaded()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "testpilot").mkdir()
    (tmp_path / "testpilot" / "agents.yaml").write_text("use: cursor", encoding="utf-8")
    done = testpilot("run", "demo")
    assert (done.exit_code, "unsupported CLI cursor" in done.output, plugin.calls) == (2, True, [])


def test_only_the_named_cases_run(loaded, testpilot, tmp_path):
    loaded([case("A"), case("B"), case("C")])
    assert testpilot("run", "demo", "--case", "A", "--case", "C").exit_code == 0
    assert [row["case_id"] for row in stored(only_run(tmp_path))[1]] == ["A", "C"]


def _summary(root: Path) -> dict:
    (path,) = root.rglob("summary.json")
    return json.loads(path.read_text(encoding="utf-8"))


def test_repeat_runs_that_many_rounds(loaded, testpilot, tmp_path):
    loaded()
    assert testpilot("run", "demo", "--repeat", "2").exit_code == 0
    assert _summary(tmp_path)["round_counts"] == {"Pass": 2}


def test_duration_starts_a_repeat_and_stop_on_fail_ends_it(loaded, testpilot, tmp_path):
    loaded(evaluate=False)
    assert testpilot("run", "demo", "--duration", "1h30m", "--stop-on-fail").exit_code == 1
    assert _summary(tmp_path)["reason"] == "round 1 had a FailTest"


@pytest.mark.parametrize("first_round", ["no case selected", "case left out"])
def test_a_repeat_with_an_incomplete_round_exits_with_3(loaded, testpilot, first_round):
    rounds = []

    def prepare_run(self, _case_ids):
        rounds.append(1)
        empty = first_round == "no case selected" and len(rounds) == 1
        return PreparedRun(cases=[] if empty else self.discover_cases(), artifacts={})

    def runner(context):
        for one in context.cases[len(rounds) == 1:]:
            context.run_case(one)

    loaded(runner=runner, prepare_run=prepare_run)
    assert testpilot("run", "demo", "--repeat", "2").exit_code == 3


def test_a_case_that_disappears_during_a_repeat_exits_with_3_and_names_the_results(loaded, testpilot, tmp_path):
    cases = [case("A")]
    loaded(cases, teardown=lambda *_args: cases.clear())
    done = testpilot("run", "demo", "--case", "A", "--repeat", "3")
    assert done.exit_code == 3, done.output
    assert "reason: round 2 error: no such case: A" in done.output and "/repeat-" in done.output
    assert _summary(tmp_path)["round_counts"] == {"Pass": 1, "Incomplete": 1}


def test_why_the_report_template_was_not_used_is_printed(loaded, testpilot, tmp_path):
    (tmp_path / "t.md").write_text("{{status}} {{nope}}\n", encoding="utf-8")
    loaded(report_template=lambda self: tmp_path / "t.md")
    done = testpilot("run", "demo")
    assert done.exit_code == 0 and "\nreport: t.md: line 1: unknown field {{nope}}\n" in done.output


@pytest.mark.parametrize("way", ["run", "list-cases", "folder"])
@pytest.mark.parametrize("source, said", [
    (SOURCE.replace('"2.0"', '"1.7"'), "requested SDK API version 1.7"),
    ("import testpilot.transport\n" + SOURCE, "No module named 'testpilot.transport'"),
    ("import no_such_library\n" + SOURCE, "No module named 'no_such_library'"),
    ("import testpilot.api\ntestpilot.api.TransportBase\n" + SOURCE, "has no attribute 'TransportBase'"),
    ("raise RuntimeError('no licence')\n", "no licence"),
    ("def broken(:\n", "invalid syntax"),
], ids=["1.7", "removed module", "missing library", "removed name", "error", "syntax"])
def test_a_plugin_that_cannot_be_loaded_exits_with_2_and_advice(installed, project, testpilot, way, source, said):
    if way == "folder":
        done = testpilot(project(source))
    else:
        installed(source)
        done = testpilot(way, "demo")
    assert done.exit_code == 2, done.output
    assert said in done.output and "keep testpilot-core<1.0" in done.output


@pytest.mark.parametrize("command", [["run", "demo"], ["list-cases", "demo"]])
@pytest.mark.parametrize("line", ["password: hunter2: x", "password: *hunter2"])
def test_a_broken_testbed_exits_with_2_and_quotes_nothing(loaded, testpilot, tmp_path, command, line):
    loaded()
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "testbed.yaml").write_text(f"testbed:\n  {line}\n", encoding="utf-8")
    done = testpilot(*command)
    assert done.exit_code == 2, done.output
    assert "configs/testbed.yaml cannot be used" in done.output and "line 2" in done.output
    assert "hunter2" not in done.output


def test_a_broken_testbed_of_another_plugin_does_not_matter(loaded, testpilot, tmp_path):
    loaded()
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "testbed.yaml").write_text(staged_marker("other") + "testbed: [x\n", encoding="utf-8")
    assert testpilot("list-plugins").exit_code == 0
    assert testpilot("run", "demo").exit_code == 0
    assert stored(only_run(tmp_path))[0]["testbed"]["path"] is None


def test_an_orchestrator_made_for_one_plugin_gives_its_testbed_to_no_other(loaded, tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "testbed.yaml.example").write_text("testbed: {site: a}\n", encoding="utf-8")
    loaded(name="a", folder=tmp_path / "a")
    loaded(folder=tmp_path / "b")
    orchestrator = get_orchestrator(SimpleNamespace(obj={"root": tmp_path}), "a")
    assert orchestrator.config.raw == {"testbed": {"site": "a"}}
    orchestrator.run("demo")
    assert stored(only_run(tmp_path))[0]["testbed"]["path"] is None


def test_list_plugins_shows_the_installed_version(installed, testpilot):
    installed()
    done = testpilot("list-plugins")
    assert done.exit_code == 0 and "demo  v1.2.3 (1 cases)" in done.output.splitlines()


def test_list_plugins_names_a_broken_plugin_and_goes_on(installed, testpilot):
    installed("raise RuntimeError('no licence')\n")
    done = testpilot("list-plugins")
    assert done.exit_code == 0 and "demo  error: no licence" in done.output.splitlines()


def test_list_cases(installed, testpilot):
    installed()
    assert testpilot("list-cases", "demo").output.splitlines() == ["Cases: demo", "ID  Name  Steps", "A  first  1"]


def test_list_cases_of_an_empty_plugin(loaded, testpilot):
    loaded([])
    assert testpilot("list-cases", "demo").output == "No cases found for plugin 'demo'.\n"


def test_a_project_folder_takes_the_options_of_run(project, testpilot, tmp_path):
    done = testpilot(project(), "--case", "A", "--repeat", "2")
    assert done.exit_code == 0, done.output
    assert _summary(tmp_path)["round_counts"] == {"Pass": 2}


def test_a_project_folder_can_bring_a_command_group(project, testpilot):
    source = SOURCE + """
    def register_cli(self, registrar):
        import click
        group = click.Group("demo")
        group.command("hello")(lambda: click.echo("hi"))
        registrar.add_group(group)
"""
    done = testpilot(project(source), "hello")
    assert (done.exit_code, done.output) == (0, "hi\n")


def test_a_project_whose_command_cannot_be_registered_exits_with_2(project, testpilot):
    source = SOURCE + "    def register_cli(self, registrar): raise RuntimeError('boom')\n"
    done = testpilot(project(source))
    assert done.exit_code == 2 and "plugin 'demo' failed to register its CLI: boom" in done.output


def test_a_bare_folder_name_is_a_project_unless_a_command_has_that_name(project, testpilot, tmp_path, monkeypatch):
    project()
    (tmp_path / "list-plugins").mkdir()
    monkeypatch.chdir(tmp_path)
    assert testpilot("project").exit_code == 0
    assert testpilot("list-plugins").exit_code == 0  # an empty folder is no project: that would be 2
    assert "No such command 'nope'" in testpilot("nope").output


def test_a_plugin_cannot_replace_a_command_of_core(installed, capsys):
    installed(SOURCE + """
    def register_cli(self, registrar):
        import click
        registrar.add_command(click.Command("extra"))
        registrar.add_command(click.Command("run"))
""")
    own = click.Command("run")
    root = click.Group(commands={"run": own})
    _register_plugins(root)
    assert root.commands["run"] is own and "extra" not in root.commands
    assert "skipped plugin 'demo' CLI: plugin attempted to replace existing command(s): run" in capsys.readouterr().err


def test_an_empty_word_is_neither_a_command_nor_a_folder(testpilot):
    done = testpilot("")
    assert done.exit_code == 2 and "No such command ''" in done.output


def test_without_a_command_the_help_is_shown(testpilot):
    done = testpilot()
    assert done.exit_code == 0 and done.output.startswith("Usage: ")


def test_the_module_can_be_run(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ["testpilot", "--root", str(tmp_path), "run", "nope"])
    monkeypatch.delitem(sys.modules, "testpilot.cli")
    with pytest.raises(SystemExit) as done:
        runpy.run_module("testpilot.cli", run_name="__main__")
    assert done.value.code == 2
