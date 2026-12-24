"""``--update``, ``--verify-install``, ``install-migrate`` and ``install-doctor``, through the real command."""

from __future__ import annotations

import importlib.metadata
import signal
import site
from pathlib import Path

import pytest
from click.testing import CliRunner

from testpilot import cli
from tests.test_cli_run import SOURCE, installed  # noqa: F401

MANIFEST = "core: {distribution: testpilot-core}\nplugins:\n- {name: listed, repo: x/listed, api_version: '2.0'}\n"


def _script(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """An empty managed installation, on a machine without other plugins or other pythons."""
    home = tmp_path / "home"
    (home / ".venv" / "bin").mkdir(parents=True)
    monkeypatch.setenv("TESTPILOT_HOME", str(home))
    monkeypatch.setenv("TESTPILOT_BIN_DIR", str(tmp_path / "bin"))
    monkeypatch.setenv("TESTPILOT_SKILLS_DIR", str(tmp_path / "skills"))
    monkeypatch.setattr(site, "USER_SITE", str(tmp_path / "user-site"))
    _script(tmp_path / "path" / "python3", "exit 1")
    monkeypatch.setenv("PATH", str(tmp_path / "path"))
    every = importlib.metadata.entry_points
    monkeypatch.setattr(
        importlib.metadata, "entry_points", lambda **group: [e for e in every(**group) if e.dist.name == "tp-demo"]
    )
    return home


def testpilot(*args: str):
    return CliRunner().invoke(cli.main, args)


testpilot.__test__ = False


# --- --update ---------------------------------------------------------------


@pytest.fixture
def update(home, tmp_path, monkeypatch):
    """Run ``--update`` of a checkout in tmp_path whose install.sh is *installer*."""
    def run(installer: str, *ref: str, verify: str = "exit 0", manifest: str = MANIFEST):
        _script(tmp_path / "scripts" / "install.sh", f'PATH=/usr/bin:/bin\ncd "$TESTPILOT_HOME"\n{installer}')
        _script(home / ".venv" / "bin" / "python", verify)
        (tmp_path / "install-manifest.yaml").write_text(manifest, encoding="utf-8")
        monkeypatch.setattr(cli, "__file__", str(tmp_path / "src" / "testpilot" / "cli.py"))
        monkeypatch.setenv("PATH", "/usr/bin:/bin")
        return testpilot("--update", *ref)
    return run


@pytest.mark.parametrize("ref, given", [([], "main"), (["v1.1.0"], "v1.1.0")])
def test_update_hands_the_ref_to_the_installer_and_promises_nothing_else(home, update, ref, given):
    done = update('echo "$TESTPILOT_REF" > ref', *ref)
    assert (done.exit_code, done.output) == (0, "Update complete.\n")
    assert (home / "ref").read_text(encoding="utf-8") == f"{given}\n"


def test_update_help_says_what_ref_does():
    words = " ".join(testpilot("--help").output.split())
    assert "Install what install-manifest.yaml names at the git REF (default: main), then exit." in words
    assert "not yet implemented" not in words


def test_ctrl_c_during_an_update_lets_the_installer_put_the_old_one_back(home, update):
    before = signal.getsignal(signal.SIGINT)
    # Python kills a child 0.25 s after Ctrl-C when it does not wait for it on purpose.
    done = update("mv .venv .venv.prev; kill -INT $PPID; sleep 0.5; mv .venv.prev .venv; exit 130")
    assert (home / ".venv").is_dir() and not (home / ".venv.prev").exists()
    assert (done.exit_code, "the previous installation was kept" in done.output) == (1, True), done.output
    assert signal.getsignal(signal.SIGINT) is before


@pytest.mark.parametrize("installer, kept", [
    ("exit 1", True),
    ("mv .venv old; mkdir .venv; rm -r old; exit 1", False),
    ("mv .venv .venv.prev; exit 1", False),
], ids=["nothing changed", "already replaced", "stopped half-way"])
def test_update_says_that_the_old_one_was_kept_only_when_it_was(update, installer, kept):
    done = update(installer)
    assert done.exit_code == 1
    assert ("the previous installation was kept" in done.output) is kept
    assert ("run the installer again" in done.output) is not kept


def test_update_removes_no_plugin_the_installer_put_there(home, update, installed):  # noqa: F811
    installed()  # "demo" is not in the packaged manifest
    _script(home / ".venv" / "bin" / "pip", 'echo "$@" > "$TESTPILOT_HOME/pip-was-called"')
    assert update("exit 0").exit_code == 0
    assert "demo" in cli._probe_installed_plugins()
    assert not (home / "pip-was-called").exists()


def test_update_fails_when_the_new_installation_is_not_healthy(update):
    done = update("exit 0", verify="echo FAIL core; exit 1")
    assert done.exit_code == 1
    assert "FAIL core" in done.output and "did not pass verify-install" in done.output


def test_update_with_a_broken_packaged_manifest_changes_nothing(home, update):
    done = update("touch ran", manifest="core: [\n")
    assert done.exit_code == 1 and "No plugins were changed." in done.output
    assert not (home / "ran").exists()


def test_the_file_in_the_wheel_wins_over_a_checkout(tmp_path, monkeypatch):
    package = tmp_path / "testpilot"
    monkeypatch.setattr(cli, "__file__", str(package / "cli.py"))
    (package / "_install").mkdir(parents=True)
    (package / "_install" / "install-manifest.yaml").write_text(MANIFEST, encoding="utf-8")
    assert [plugin.name for plugin in cli._resolve_manifest("main").plugins] == ["listed"]


# --- --verify-install -------------------------------------------------------


def test_verify_install_lists_core_and_plugins(home, tmp_path, installed):  # noqa: F811
    installed()
    _script(tmp_path / "bin" / "testpilot", f'exec "{home}/.venv/bin/testpilot" "$@"')
    done = testpilot("--verify-install")
    assert done.exit_code == 0, done.output
    assert "OK plugin: demo 1.2.3 (api 2.0)" in done.output
    assert done.output.startswith("OK core: ") and done.output.endswith("verify-install: all checks passed\n")
    assert "WARN testpilot importable" not in done.output and "WARN wrapper" not in done.output


@pytest.mark.parametrize("source, said", [
    ("raise RuntimeError('no licence')\n", "FAIL plugin: demo failed to load (RuntimeError)"),
    (SOURCE + "    def verify_install(self): return 'fine'\n",
     "FAIL plugin_health demo: verify_install must return a list of (bool, str) checks"),
    (SOURCE + "    def verify_install(self): return [(True, 'OK'), 'fine']\n", "FAIL plugin_health demo: invalid check row 1"),
    (SOURCE + "Plugin.__module__ = 'nowhere'\n", "FAIL plugin_health demo: module ownership could not be verified"),
], ids=["does not load", "no list", "wrong row", "unknown origin"])
def test_verify_install_fails_for_a_plugin_that_is_not_healthy(home, installed, source, said):  # noqa: F811
    installed(source)
    done = testpilot("--verify-install")
    assert done.exit_code == 1
    assert said in done.output.splitlines()


def test_verify_install_without_an_installed_core_fails(home, monkeypatch):
    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    done = testpilot("--verify-install")
    assert done.exit_code == 1 and "FAIL core: testpilot-core not importable" in done.output


def test_verify_install_warns_about_things_that_get_in_the_way(home, tmp_path, monkeypatch):
    _script(tmp_path / "bin" / "testpilot", "exec /elsewhere/testpilot")
    _script(tmp_path / "path" / "python3", "echo /elsewhere/testpilot")
    monkeypatch.setattr(cli, "_SKILL_NAME", "no-such-skill")
    done = testpilot("--verify-install")
    assert done.exit_code == 0
    assert "WARN wrapper does not resolve to managed venv" in done.output
    assert "WARN testpilot importable outside managed venv: /elsewhere/testpilot" in done.output
    assert "WARN packaged skill no-such-skill missing" in done.output


@pytest.mark.parametrize("python", ["broken", "missing"])
def test_verify_install_does_without_another_python(home, tmp_path, monkeypatch, python):
    if python == "broken":
        (tmp_path / "path" / "python3").write_text("not a program", encoding="utf-8")
    else:
        monkeypatch.setattr(cli, "_system_python_outside", lambda _venv_bin: None)
    done = testpilot("--verify-install")
    assert done.exit_code == 0 and "importable outside" not in done.output


@pytest.fixture
def checkout(home, tmp_path) -> Path:
    """A healthy managed git checkout, the layout before wheels."""
    source = home / "src"
    (source / "src" / "testpilot").mkdir(parents=True)
    (source / "VERSION").write_text("1.0.0\n", encoding="utf-8")
    (source / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n', encoding="utf-8")
    (source / "src" / "testpilot" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "skills" / "testpilot-plugin-authoring").mkdir(parents=True)
    _script(home / ".venv" / "bin" / "testpilot", "exit 0")
    _script(tmp_path / "bin" / "testpilot", f'exec "{home}/.venv/bin/testpilot" "$@"')
    return source


def test_verify_install_of_a_healthy_checkout(checkout):
    done = testpilot("--verify-install")
    assert done.exit_code == 0, done.output
    assert "OK version_mirrors: all at 1.0.0" in done.output


@pytest.mark.parametrize("file, text, said", [
    ("bin/testpilot", "exec /elsewhere/testpilot", "FAIL wrapper does not reference managed venv"),
    ("home/src/VERSION", "1.0.1", "FAIL version_mirrors misaligned"),
    ("home/src/pyproject.toml", "[project", "FAIL version_mirrors metadata errors"),
])
def test_verify_install_of_a_broken_checkout_fails(checkout, tmp_path, file, text, said):
    (tmp_path / file).write_text(text, encoding="utf-8")
    done = testpilot("--verify-install")
    assert done.exit_code == 1 and said in done.output


def test_verify_install_of_a_checkout_without_its_command_fails(checkout, home):
    (home / ".venv" / "bin" / "testpilot").unlink()
    done = testpilot("--verify-install")
    assert done.exit_code == 1 and "FAIL console_script not found" in done.output


# --- install-migrate, install-doctor ----------------------------------------


def test_install_migrate_removes_every_older_installation(home, tmp_path):
    log = tmp_path / "log"
    _script(tmp_path / "path" / "pipx", f'echo "pipx $*" >> "{log}"\necho testpilot-core 0.3.9')
    _script(tmp_path / "path" / "python3", f'echo "python3 $1 $2 $3" >> "{log}"\necho /elsewhere/testpilot')
    (tmp_path / "user-site" / "testpilot_core-0.3.9.dist-info").mkdir(parents=True)
    (home / "src" / "docs").mkdir(parents=True)
    done = testpilot("install-migrate")
    assert done.exit_code == 0 and "Legacy migration complete." in done.output
    assert log.read_text(encoding="utf-8").splitlines()[:4] == [
        "pipx list --short", "python3 -m pip uninstall", "pipx uninstall testpilot", "pipx uninstall testpilot-core",
    ]
    assert [path.name for path in home.iterdir()] == [".venv"]
    assert "WARN: testpilot still importable outside the managed venv: /elsewhere/testpilot" in done.output


def test_install_migrate_on_a_clean_machine_does_nothing(home):
    done = testpilot("install-migrate")
    assert (done.exit_code, done.output) == (0, "No legacy testpilot installs detected; nothing to migrate.\n")


@pytest.mark.parametrize("api_version, code, said", [
    ("2.0", 0, "manifest compatible\n"),
    ("1.7", 1, "plugin 'listed' requested SDK API version 1.7"),
])
def test_install_doctor_reads_the_manifest_in_the_working_folder(tmp_path, monkeypatch, api_version, code, said):
    (tmp_path / "install-manifest.yaml").write_text(MANIFEST.replace("2.0", api_version), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    done = testpilot("install-doctor")
    assert done.exit_code == code and done.output.startswith(said)
