"""The run record names the core, plugin and cases that really ran (#71). One test per acceptance line."""
from __future__ import annotations

import base64
import getpass
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import tracemalloc

import pytest

from testpilot.core import provenance
from testpilot.core.orchestrator import Orchestrator
from testpilot.core.plugin_loader import PluginLoader
from tests.demo import case, make_plugin, only_run, run, stored

PLUGIN = '''
from pathlib import Path
from testpilot.api import PluginBase, load_cases_dir

class Plugin(PluginBase):
    api_version = "2.0"
    name = "demo"
    version = "0.1.0"

    def discover_cases(self):
        return load_cases_dir(self.cases_dir)

    def execute_step(self, case, step, topology):
        return {"success": True, "output": step["command"]}

    def evaluate(self, case, results):
        return True
'''
CASE = "id: a\nname: a\nsteps: [{id: s, command: %s}]\npass_criteria: [x]\n"


def git(folder, *words):
    settings = ("user.name=t", "user.email=t@example.org", "commit.gpgsign=false", "protocol.file.allow=always")
    subprocess.run(["git", *(word for item in settings for word in ("-c", item)), *words],
                   cwd=folder, check=True, capture_output=True)


def commit(folder):
    git(folder, "init")
    git(folder, "add", ".")
    git(folder, "commit", "-m", "x")


def installed(site, *names):
    """Describe the files *names* below *site* as one wheel that was installed there."""
    folder = site / "demo-0.1.0.dist-info"
    folder.mkdir()
    (folder / "METADATA").write_text("Metadata-Version: 2.1\nName: demo\nVersion: 0.9.0\n")
    lines = [f"{folder.name}/RECORD,,\n"]
    for name in (*names, f"{folder.name}/METADATA"):
        digest = hashlib.sha256((site / name).read_bytes()).digest()
        lines.append(f"{name},sha256={base64.urlsafe_b64encode(digest).decode().rstrip('=')},1\n")
    (folder / "RECORD").write_text("".join(lines))
    return importlib.metadata.PathDistribution(folder)


@pytest.fixture
def demo(tmp_path, monkeypatch):
    """A plugin package on disk. ``run()`` loads it afresh, as a new process does."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    package = tmp_path / "work" / "demo"
    (package / "cases").mkdir(parents=True)
    (package / "plugin.py").write_text(PLUGIN)
    (package / "cases" / "a.yaml").write_text(CASE % "one")

    def run(change=lambda plugin: None, distribution=None):
        monkeypatch.setattr(provenance, "_FIRST_SEEN", {})
        space = {"__file__": str(package / "plugin.py"), "__name__": "demo_plugin"}
        exec(compile((package / "plugin.py").read_text(), str(package / "plugin.py"), "exec"), space)
        plugin = space["Plugin"]()
        plugin_type = type(plugin)
        plugin_type.plugin_root = package
        plugin_type.cases_dir = package / "cases"
        change(plugin)
        monkeypatch.setattr(PluginLoader, "load", lambda self, name: plugin)
        monkeypatch.setattr(PluginLoader, "distribution_of", lambda self, name: distribution)
        payload = Orchestrator(project_root=tmp_path / "root").run("demo")
        text = (Path(payload["artifact_dir"]) / "run.json").read_text(encoding="utf-8")
        return {**json.loads(text)["provenance"], "text": text}

    run.package = package
    return run


def test_every_path_writes_a_record(demo):
    class Own:
        def run(self, context):
            for selected in context.cases:
                context.record(selected["id"], passed=True)

    own = demo(lambda plugin: setattr(plugin, "create_runner", lambda: Own()))
    assert own["plugin"]["sha256"] == demo()["plugin"]["sha256"]
    assert own["core"]["files"] > 40 and own["sdk"] == "2.0" and list(own["cases"]) == ["a"]


def test_one_changed_plugin_line_changes_the_record(demo):
    before = demo()
    (demo.package / "plugin.py").write_text(PLUGIN + "# changed\n")
    after = demo()
    assert before["plugin"]["version"] == after["plugin"]["version"] == "0.1.0"
    assert before["plugin"]["sha256"] != after["plugin"]["sha256"]
    assert before["core"]["sha256"] == after["core"]["sha256"] and before["cases"] == after["cases"]


def test_one_changed_case_changes_the_record(demo):
    before = demo()
    (demo.package / "cases" / "a.yaml").write_text(CASE % "two")
    assert before["cases"]["a"] != demo()["cases"]["a"]


def test_git_states_are_told_apart(demo):
    def state():
        record = demo()
        return record["plugin"]["git"], [text for text in record["reasons"] if text.startswith("plugin")]

    assert state() == ({"state": "not_in_git"}, ["plugin: not_in_git"])
    git(demo.package.parent, "init")
    assert state() == ({"state": "untracked"}, ["plugin: untracked"])
    beside = demo.package.parent / "notes.txt"
    beside.touch()
    commit(demo.package.parent)
    beside.write_text("not a file of the plugin")
    committed, reasons = state()
    assert (committed["state"], len(committed["commit"]), reasons) == ("committed", 40, [])
    (demo.package / "plugin.py").write_text(PLUGIN + "\n")
    (demo.package / "new.py").write_text("")
    modified, reasons = state()
    assert (modified["state"], modified["modified_files"], modified["untracked_files"]) == ("modified", 1, 1)
    assert reasons == ["plugin: modified"]


def test_edited_installed_file_is_listed(demo):
    wheel = installed(demo.package.parent, "demo/plugin.py", "demo/cases/a.yaml")
    clean = demo(distribution=wheel)
    assert (clean["plugin"]["install"], clean["plugin"]["record_mismatch"]) == ("wheel", [])
    assert clean["plugin"]["version"] == "0.9.0"  # of the package, not what the plugin says
    (demo.package / "plugin.py").write_text(PLUGIN + "# patched in place\n")
    edited = demo(distribution=wheel)
    assert edited["plugin"]["record_mismatch"] == ["plugin.py"]
    assert "plugin: installed files differ from the wheel" in edited["reasons"]
    assert edited["source_fixed"] is False


@pytest.mark.parametrize("origin, install, said", [
    ({"dir_info": {}}, "folder", ["plugin: installed from a folder, commit unknown"]),
    ({"archive_info": {}}, "wheel", []),
])
def test_a_plugin_installed_from_a_folder_has_no_fixed_source(demo, origin, install, said):
    wheel = installed(demo.package.parent, "demo/plugin.py", "demo/cases/a.yaml")
    (demo.package.parent / "demo-0.1.0.dist-info" / "direct_url.json").write_text(json.dumps({"url": "file:///x", **origin}))
    record = demo(distribution=wheel)
    assert (record["plugin"]["install"], record["plugin"]["record_mismatch"]) == (install, [])
    assert [reason for reason in record["reasons"] if reason.startswith("plugin")] == said


def test_a_reporter_gets_the_version_that_is_installed(demo):
    seen = []

    class Reporter:
        def build_reports(self, result):
            seen.append(result.plugin_version)
            return {}

    wheel = installed(demo.package.parent, "demo/plugin.py", "demo/cases/a.yaml")
    demo(lambda plugin: setattr(plugin, "create_reporter", Reporter), wheel)
    assert seen == ["0.9.0"]


def test_an_editable_installation_is_judged_by_git_and_not_by_the_wheel(demo):
    wheel = installed(demo.package.parent, "demo/plugin.py")
    (demo.package.parent / "demo-0.1.0.dist-info" / "direct_url.json").write_text('{"dir_info": {"editable": true}}')
    commit(demo.package.parent)
    plugin = demo(distribution=wheel)["plugin"]
    assert (plugin["install"], plugin["git"]["state"], "record_mismatch" in plugin) == ("editable", "committed", False)


@pytest.mark.parametrize("name, edit", [
    ("plugin.py", lambda path: path.write_text(PLUGIN + "# during the run\n")), ("new.py", Path.touch), ("old.py", Path.unlink),
])
def test_edit_during_the_run_is_reported(demo, name, edit):
    (demo.package / "old.py").touch()

    def edits_itself(plugin):
        def setup_env(case, topology):
            edit(demo.package / name)
            return True

        plugin.setup_env = setup_env

    record = demo(edits_itself)
    assert record["plugin"]["changed_during_run"] == [name]
    assert "plugin: changed during the run" in record["reasons"]


def test_plugin_without_new_hooks_gets_a_record(demo):
    for name in ("report_template", "report_fields", "testbed_report_keys", "request_takeover"):
        assert name not in PLUGIN
    assert demo()["plugin"]["files"] == 2


def test_record_holds_no_absolute_path_or_account(demo, tmp_path, monkeypatch):
    monkeypatch.setenv("LOGNAME", "some-account")  # a real name can be a word of the record, such as "demo"
    text = demo()["text"]
    for private in (str(tmp_path), str(Path.home()), str(Path(provenance.__file__).parent), getpass.getuser()):
        assert private not in text


def test_what_cannot_be_collected_says_why_and_changes_no_verdict(demo, monkeypatch):
    def broken(root):
        raise PermissionError("secret path")

    monkeypatch.setattr(provenance, "git_state", broken)
    record = demo()
    assert record["plugin"]["error"] == "PermissionError"
    assert "plugin: not collected (PermissionError)" in record["reasons"]
    assert json.loads(record["text"])["overall"] == "PASS" and "secret path" not in record["text"]


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize("when", ["before", "during"])
def test_source_that_cannot_be_read_is_a_reason_and_never_costs_a_round(tmp_path, kind, when):
    folder = tmp_path / "demo"
    locked = folder / "locked"
    (locked if kind == "folder" else folder).mkdir(parents=True)

    def lock(_case=None, _topology=None):
        if kind == "file":
            locked.touch()
        locked.chmod(0)
        return True

    if when == "before":
        lock()
    result = run(make_plugin(folder, [case("A")], setup_env=lock), tmp_path, repeat=2)
    locked.chmod(0o700)
    rounds = sorted((tmp_path / "plugins" / "demo" / "reports").glob("2*"))
    assert (result["overall"], len(rounds)) == ("PASS", 2)
    for record, _rows in map(stored, rounds):
        assert (record["status"], (rounds[0] / "report.md").is_file()) == ("ok", True)
        assert "plugin: not collected (PermissionError)" in record["provenance"]["reasons"]


@pytest.mark.parametrize("line", ["m: {1: up, two: down}", "m: {2026-01-01: up}", "m: {null: 1, on: 2, a: 3}"])
def test_every_case_yaml_can_hold_has_a_digest(demo, line):
    before = demo()
    (demo.package / "cases" / "a.yaml").write_text(CASE % "one" + line + "\n")
    after = demo()
    assert json.loads(after["text"])["overall"] == "PASS"
    assert before["cases"]["a"] != after["cases"]["a"]


@pytest.mark.parametrize("folder", ["reports", "lib/reports"])
def test_code_in_a_folder_named_reports_is_source(demo, folder):
    code = demo.package / folder / "verdict.py"
    code.parent.mkdir(parents=True)
    code.write_text("LIMIT = 1\n")
    before = demo()
    code.write_text("LIMIT = 2\n")
    assert before["plugin"]["sha256"] != demo()["plugin"]["sha256"]


def test_a_class_in_a_sub_package_records_the_whole_package(demo):
    (demo.package / "adapter").mkdir()
    for name in ("__init__.py", "adapter/__init__.py", "verdict.py"):
        (demo.package / name).touch()

    def lies_below(plugin):
        type(plugin).plugin_root = demo.package / "adapter"

    before = demo(lies_below)
    (demo.package / "verdict.py").write_text("LIMIT = 2\n")
    after = demo(lies_below)
    assert before["plugin"]["files"] == 5 and before["plugin"]["sha256"] != after["plugin"]["sha256"]


def test_what_core_and_python_write_is_not_the_plugins_source(tmp_path):
    folder = tmp_path / "plugins" / "demo"  # core writes the runs of this plugin right into its folder
    folder.mkdir(parents=True)
    (folder / "plugin.py").touch()
    commit(tmp_path)

    def compiled(_case, _topology):
        (folder / "__pycache__").mkdir(exist_ok=True)
        (folder / "__pycache__" / "plugin.cpython-311.pyc").touch()
        return True

    run(make_plugin(folder, [case("A")], setup_env=compiled), tmp_path, repeat=3)
    for directory in (folder / "reports").glob("2*"):
        plugin = stored(directory)[0]["provenance"]["plugin"]
        assert (plugin["files"], plugin["changed_during_run"]) == (1, [])
        assert (plugin["git"]["state"], plugin["git"]["untracked_files"]) == ("committed", 0)


def test_every_package_of_the_wheel_is_compared_and_nothing_else(demo):
    names = ["demo/plugin.py", "demo/cases/a.yaml", "demo/reports/page.html", "demo/.defaults.yaml", "tools/__init__.py", "tools/old.py"]
    for name in names[2:]:
        path = demo.package.parent / name
        path.parent.mkdir(exist_ok=True)
        path.touch()
    wheel = installed(demo.package.parent, *names)
    assert demo(distribution=wheel)["plugin"]["record_mismatch"] == []
    (demo.package.parent / "tools" / "__init__.py").write_text("LIMIT = 2\n")
    (demo.package.parent / "tools" / "old.py").unlink()
    (demo.package / "added.py").touch()
    assert demo(distribution=wheel)["plugin"]["record_mismatch"] == ["added.py", "tools/__init__.py", "tools/old.py"]


def test_a_plugin_of_one_module_does_not_answer_for_its_neighbours(demo):
    (demo.package / "neighbour.py").touch()  # the package folder plays site-packages here
    wheel = installed(demo.package, "plugin.py", "cases/a.yaml")
    clean = demo(distribution=wheel)["plugin"]
    assert (clean["files"], clean["record_mismatch"], clean["changed_during_run"]) == (2, [], [])
    (demo.package / "plugin.py").write_text(PLUGIN + "# patched in place\n")
    assert demo(distribution=wheel)["plugin"]["record_mismatch"] == ["plugin.py"]


@pytest.mark.parametrize("script, reason", [
    ('case "$*" in *status*) exit 128;; esac\nexec "$GIT" "$@"', "CalledProcessError"),
    ("exec sleep 5", "TimeoutExpired"),
    (None, "FileNotFoundError"),
])
def test_a_git_that_does_not_answer_is_never_taken_for_committed(demo, tmp_path, monkeypatch, script, reason):
    commit(demo.package.parent)
    programs = tmp_path / "programs"
    programs.mkdir()
    monkeypatch.setenv("GIT", shutil.which("git"))
    monkeypatch.setenv("PATH", f"{programs}:{os.environ['PATH']}" if script else str(programs))
    if script:
        (programs / "git").write_text(f"#!/bin/sh\n{script}\n")
        (programs / "git").chmod(0o755)
    if reason == "TimeoutExpired":  # do not wait for the real limit
        start = subprocess.run
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: start(*a, **{**k, "timeout": k["timeout"] / 50}))
    record = demo()
    assert record["plugin"]["files"] == 2 and "git" not in record["plugin"]
    assert f"plugin: not collected ({reason})" in record["reasons"]


def test_an_ignored_module_is_not_committed(demo):
    (demo.package.parent / ".gitignore").write_text("limits.py\n")
    (demo.package / "limits.py").touch()
    commit(demo.package.parent)
    record = demo()
    assert record["plugin"]["git"]["untracked_files"] == 1 and "plugin: modified" in record["reasons"]


def test_an_edited_submodule_is_modified_whatever_git_is_told_to_ignore(demo, tmp_path):
    source, project = tmp_path / "source", demo.package.parent
    source.mkdir()
    (source / "limits.py").touch()
    commit(source)
    git(project, "init")
    git(project, "submodule", "add", str(source), "demo/sub")
    git(project, "config", "submodule.demo/sub.ignore", "dirty")
    commit(project)
    assert demo()["plugin"]["git"]["state"] == "committed"
    (demo.package / "sub" / "limits.py").write_text("LIMIT = 2\n")
    assert demo()["plugin"]["git"]["state"] == "modified"


def test_a_git_hook_does_not_lead_to_another_repository(demo, tmp_path, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    (other / "x").touch()
    commit(other)
    commit(demo.package.parent)
    expected = demo()["plugin"]["git"]
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    assert demo()["plugin"]["git"] == expected


def test_the_hash_is_that_of_the_code_in_memory(tmp_path):
    folder = tmp_path / "demo"
    folder.mkdir()
    (folder / "verdict.py").write_text("LIMIT = 1\n")

    def edit(_case, _topology):
        (folder / "verdict.py").write_text("LIMIT = 2\n")
        return True

    run(make_plugin(folder, [case("A")], setup_env=edit), tmp_path, repeat=2)
    first, second = (stored(path)[0]["provenance"]["plugin"] for path in sorted((tmp_path / "plugins/demo/reports").glob("2*")))
    assert first["sha256"] == second["sha256"]  # Python does not load the edited file again
    assert first["changed_during_run"] == second["changed_during_run"] == ["verdict.py"]


def test_the_cases_are_recorded_as_they_were_loaded(tmp_path):
    seen = []

    def runner(context):
        seen.append(json.loads((context.artifact_dir / "run.json").read_text())["provenance"]["cases"])
        context.cases[0]["name"] = "changed by the runner"
        context.record("A", passed=True)

    run(make_plugin(tmp_path / "demo", [case("A")], runner=runner), tmp_path)
    assert stored(only_run(tmp_path))[0]["provenance"]["cases"] == seen[0]


def test_core_that_is_not_installed_has_no_version(demo, monkeypatch):
    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "distribution", missing)
    core = demo()["core"]
    assert (core["version"], core["install"]) == ("unknown", "path")


def test_a_large_file_is_hashed_in_pieces(tmp_path):
    with (tmp_path / "image.bin").open("wb") as stream:
        stream.truncate(32 << 20)
    tracemalloc.start()
    provenance.hash_files(tmp_path)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 4 << 20
