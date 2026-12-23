"""The run record names the core, plugin and cases that really ran (#71). One test per acceptance line."""
from __future__ import annotations

import base64
import getpass
import hashlib
import importlib.metadata
import json
from pathlib import Path
import subprocess

import pytest

from testpilot.core import provenance
from testpilot.core.orchestrator import Orchestrator
from testpilot.core.plugin_loader import PluginLoader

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
            for case in context.cases:
                context.record(case["id"], passed=True)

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
    def git(*words):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *words],
                       cwd=demo.package.parent, check=True, capture_output=True)

    def state():
        record = demo()
        return record["plugin"]["git"], [text for text in record["reasons"] if text.startswith("plugin")]

    assert state() == ({"state": "not_in_git"}, ["plugin: not_in_git"])
    git("init")
    assert state() == ({"state": "untracked"}, ["plugin: untracked"])
    git("add", ".")
    git("commit", "-m", "x")
    committed, reasons = state()
    assert (committed["state"], len(committed["commit"]), reasons) == ("committed", 40, [])
    (demo.package / "plugin.py").write_text(PLUGIN + "\n")
    (demo.package / "new.py").write_text("")
    modified, reasons = state()
    assert (modified["state"], modified["modified_files"], modified["untracked_files"]) == ("modified", 1, 1)
    assert reasons == ["plugin: modified"]


def test_edited_installed_file_is_listed(demo):
    def sha(path):
        return base64.urlsafe_b64encode(hashlib.sha256(path.read_bytes()).digest()).rstrip(b"=").decode()

    folder = demo.package.parent / "demo-0.1.0.dist-info"
    folder.mkdir()
    (folder / "METADATA").write_text("Metadata-Version: 2.1\nName: demo\nVersion: 0.9.0\n")
    (folder / "RECORD").write_text("".join(
        f"demo/{name},sha256={sha(demo.package / name)},1\n" for name in ("plugin.py", "cases/a.yaml")
    ))
    installed = importlib.metadata.PathDistribution(folder)
    clean = demo(distribution=installed)
    assert (clean["plugin"]["install"], clean["plugin"]["record_mismatch"]) == ("wheel", [])
    assert clean["plugin"]["version"] == "0.9.0"  # of the package, not what the plugin says
    (demo.package / "plugin.py").write_text(PLUGIN + "# patched in place\n")
    edited = demo(distribution=installed)
    assert edited["plugin"]["record_mismatch"] == ["plugin.py"]
    assert "plugin: installed files differ from the wheel" in edited["reasons"]
    assert edited["source_fixed"] is False


def test_edit_during_the_run_is_reported(demo):
    def edits_itself(plugin):
        def setup_env(case, topology):
            (demo.package / "plugin.py").write_text(PLUGIN + "# during the run\n")
            return True

        plugin.setup_env = setup_env

    record = demo(edits_itself)
    assert record["plugin"]["changed_during_run"] == ["plugin.py"]
    assert "plugin: changed during the run" in record["reasons"]


def test_plugin_without_new_hooks_gets_a_record(demo):
    for name in ("report_template", "report_fields", "testbed_report_keys", "request_takeover"):
        assert name not in PLUGIN
    assert demo()["plugin"]["files"] == 2


def test_record_holds_no_absolute_path_or_account(demo, tmp_path):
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
