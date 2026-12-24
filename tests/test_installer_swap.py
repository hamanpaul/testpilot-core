"""The installer replaces the environment as a whole, or leaves the old one alone."""

from __future__ import annotations

from pathlib import Path

import pytest

import testpilot
from tests import test_installer
from tests.test_installer import _run_installer, _write_stub, fake_home, gh_log, stubs, uv_log  # noqa: F401

ROOT = Path(testpilot.__file__).resolve().parents[2]
MANIFEST = 'core:\n  distribution: testpilot-core\n  version: "0.3.0"\nplugins: []\n'


@pytest.fixture(autouse=True)
def the_installer_of_this_source(monkeypatch) -> None:
    """Run the install.sh that belongs to the imported testpilot, whichever source that is."""
    monkeypatch.setattr(test_installer, "INSTALL_SH", ROOT / "scripts" / "install.sh")


@pytest.fixture()
def share(fake_home: Path) -> Path:  # noqa: F811
    return fake_home / ".local" / "share" / "testpilot"


def _old_environment(path: Path, plugin: str = "") -> Path:
    (path / "bin").mkdir(parents=True)
    if plugin:  # its interpreter may be gone, so only the metadata counts
        info = path / "lib" / "python3.9" / "site-packages" / f"{plugin}-1.0.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Name: {plugin}\nVersion: 1.0\n", encoding="utf-8")
        (info / "entry_points.txt").write_text(f"[testpilot.plugins]\n{plugin} = x:Plugin\n", encoding="utf-8")
    _write_stub(path / "bin" / "testpilot", "#!/bin/sh\necho old\n")
    (path / "marker").write_text("old", encoding="utf-8")
    return path / "marker"


@pytest.mark.parametrize("breakage", [{"STUB_PIP_FAIL": "1"}, {"TESTPILOT_STUB_VERIFY_FAIL": "1"}])
def test_failed_installation_puts_the_old_environment_back(fake_home, stubs, share, breakage) -> None:  # noqa: F811
    marker = _old_environment(share / ".venv")
    result = _run_installer(fake_home, stubs, breakage)
    assert result.returncode != 0
    assert marker.read_text() == "old"
    assert "The previous installation was put back." in result.stdout
    assert not (share / ".venv.prev").exists()


def test_a_stopped_run_is_undone_by_the_next_one(fake_home, stubs, share) -> None:  # noqa: F811
    _old_environment(share / ".venv.prev")
    (share / ".venv").mkdir()  # half built by the run that was stopped
    result = _run_installer(fake_home, stubs, {"STUB_PIP_FAIL": "1"})
    assert result.returncode != 0
    assert (share / ".venv" / "marker").read_text() == "old"


def test_success_leaves_only_the_new_environment(fake_home, stubs, share) -> None:  # noqa: F811
    _old_environment(share / ".venv")
    (share / ".wheel-cache").mkdir()
    (share / ".last-good.txt").write_text("x", encoding="utf-8")
    result = _run_installer(fake_home, stubs)
    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in share.iterdir()) == [".lock", ".venv"]
    assert not (share / ".venv" / "marker").exists()


def test_a_plugin_is_never_dropped_silently(fake_home, stubs, share) -> None:  # noqa: F811
    marker = _old_environment(share / ".venv", plugin="old_plugin")
    result = _run_installer(fake_home, stubs)
    assert result.returncode != 0
    assert "Not part of this installation: old_plugin." in result.stderr
    assert "TESTPILOT_MANIFEST" in result.stderr and "delete the renamed folder" in result.stderr
    assert marker.exists()


def test_a_plugin_outside_the_manifest_is_refused(fake_home, stubs, share, tmp_path) -> None:  # noqa: F811
    marker = _old_environment(share / ".venv")
    manifest = tmp_path / "m.yaml"
    manifest.write_text(MANIFEST, encoding="utf-8")
    result = _run_installer(
        fake_home, stubs, {"TESTPILOT_MANIFEST": str(manifest)}, ["--plugins", "nope@1.0"]
    )
    assert result.returncode != 0
    assert "Plugin nope is not in the install manifest. Nothing was changed." in result.stderr
    assert marker.exists()


def test_an_unknown_manifest_section_does_not_leak_into_a_plugin(fake_home, stubs, gh_log) -> None:  # noqa: F811
    result = _run_installer(fake_home, stubs)  # the fixture ends with a "helper" section, version 0.3.2
    assert result.returncode == 0, result.stderr
    assert "helper" not in gh_log.read_text()
    assert "0.3.2" not in gh_log.read_text()


def test_broken_environment_is_named(fake_home, tmp_path) -> None:  # noqa: F811
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub(bin_dir / "gh", "#!/bin/sh\nexit 0\n")
    _write_stub(bin_dir / "uv", '#!/bin/sh\n[ "$1" = venv ] && mkdir -p "$2/bin" && touch "$2/bin/python"\nexit 0\n')
    manifest = tmp_path / "m.yaml"
    manifest.write_text(MANIFEST, encoding="utf-8")
    result = _run_installer(fake_home, bin_dir, {"TESTPILOT_MANIFEST": str(manifest)})
    assert result.returncode != 0
    assert "Virtualenv creation failed" in result.stderr


def test_release_without_a_wheel_uses_git_and_never_shows_the_token(fake_home, tmp_path, uv_log) -> None:  # noqa: F811
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub(bin_dir / "gh", "#!/bin/sh\nexit 1\n")
    _write_stub(bin_dir / "printf", "#!/bin/sh\nexit 1\n")  # a program would show its arguments in the process list
    _write_stub(
        bin_dir / "uv",
        f"""#!/bin/sh
        echo "$@" >> "{uv_log}"
        if [ "$1" = venv ]; then
            mkdir -p "$2/bin"
            printf '#!/bin/sh\\nexit 0\\n' > "$2/bin/python"
            cp "$2/bin/python" "$2/bin/testpilot"
            chmod +x "$2/bin/python" "$2/bin/testpilot"
        else
            test "$("$GIT_ASKPASS")" = sentinel-token && echo helper-answers >> "{uv_log}"
            grep -q sentinel-token "$GIT_ASKPASS" && echo TOKEN-IN-FILE >> "{uv_log}"
        fi
        exit 0
        """,
    )
    manifest = tmp_path / "m.yaml"
    manifest.write_text(MANIFEST, encoding="utf-8")
    result = _run_installer(
        fake_home, bin_dir, {"TESTPILOT_MANIFEST": str(manifest), "GH_TOKEN": "sentinel-token"}
    )
    assert result.returncode == 0, result.stderr
    log = uv_log.read_text()
    assert "git+https://github.com/hamanpaul/testpilot-core@v0.3.0" in log
    assert "helper-answers" in log and "TOKEN-IN-FILE" not in log
    assert "sentinel-token" not in result.stdout + result.stderr + log
