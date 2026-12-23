"""What install.sh and build-bundle.sh promise when a run is stopped, repeated or given an odd manifest."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from tests import test_installer
from tests.test_installer import _run_installer, _write_stub, fake_home, gh_log, stubs, uv_log  # noqa: F401
from tests.test_installer_swap import (  # noqa: F401
    MANIFEST,
    ROOT,
    _old_environment,
    share,
    the_installer_of_this_source,
)

SKILL = "testpilot-plugin-authoring"
FORK = 'core:\n  repo: someone/fork\n  version: "1.0.0"\n'
BLOCK_FORMS = [
    'plugins:\n- name: pa\n  repo: x/pa\n  version: "2.0.0"\n- name: pb\n  repo: x/pb\n  version: 3.1.0\n',
    ('plugins:\n  - api_version: "2.0"\n    name: pa\n    repo: x/pa  # why\n    version: 2.0.0\n'
     '  - version: 3.1.0\n    repo: x/pb\n\n    name: pb\nother:\n  - name: pc\n'),
]
LISTED = ["v1.0.0 someone/fork", "v2.0.0 x/pa", "v3.1.0 x/pb"]


def _downloads(log: Path) -> list[str]:
    """The wheels a script asked gh for, in order."""
    calls = log.read_text(encoding="utf-8") if log.exists() else ""
    return [" ".join(found) for found in re.findall(r"release download (\S+) --repo (\S+) --pattern \*\.whl", calls)]


def _real_environments(stubs: Path, site: Path = ROOT / "src") -> None:  # noqa: F811
    """Let the stand-in for uv build environments that run the testpilot below *site*."""
    _write_stub(stubs / "uv", f"""\
        #!/bin/sh
        [ "$1" = venv ] || exit 0
        [ -x "$4" ] || {{ echo "No interpreter found at path $4" >&2; exit 2; }}
        mkdir -p "$2/bin"
        printf '#!/bin/sh\\nPYTHONPATH="{site}" exec "{sys.executable}" "$@"\\n' > "$2/bin/python"
        printf '#!/bin/sh\\nPYTHONPATH="{ROOT}/src" exec "{sys.executable}" -m testpilot.cli "$@"\\n' > "$2/bin/testpilot"
        chmod +x "$2/bin/python" "$2/bin/testpilot"
        """)


@pytest.mark.parametrize("own, installed, refused", [
    (False, "0.10.0", True), (False, "0.3.0", False), (False, "0.2.9", False), (True, "0.10.0", False),
])
def test_only_a_manifest_of_your_own_takes_core_back(
    fake_home, stubs, share, gh_log, tmp_path, own, installed, refused,  # noqa: F811
) -> None:
    """Both manifests name core 0.3.0."""
    marker = _old_environment(share / ".venv")
    (share / f".venv/lib/python3.11/site-packages/testpilot_core-{installed}.dist-info").mkdir(parents=True)
    (tmp_path / "m.yaml").write_text(MANIFEST, encoding="utf-8")
    result = _run_installer(fake_home, stubs, {"TESTPILOT_MANIFEST": str(tmp_path / "m.yaml") if own else ""})
    assert (result.returncode != 0) is refused, result.stderr
    assert marker.exists() is refused
    if refused:
        assert "names core 0.3.0, older than the installed 0.10.0. Nothing was changed." in result.stderr
        assert _downloads(gh_log) == []


@pytest.mark.parametrize("program, reaction", [
    ("rm", "kill -9 $PPID; exit"), ("rm", "exit 1"), ("mv", '/bin/mv "$@"; kill $PPID; exit'),
])
def test_an_old_environment_never_replaces_one_that_passed(fake_home, stubs, share, program, reaction) -> None:  # noqa: F811
    """Whatever stops the installer after the check, while it renames or deletes the old environment."""
    _old_environment(share / ".venv")
    _write_stub(stubs / program, f"""\
        #!/bin/sh
        case "$*" in *.venv.old.*|*"/.venv.prev "*) {reaction};; esac
        exec /bin/{program} "$@"
        """)
    first = _run_installer(fake_home, stubs)
    assert "kill" in reaction or first.returncode == 0, first.stderr
    assert _run_installer(fake_home, stubs, {"STUB_PIP_FAIL": "1"}).returncode != 0
    assert (share / ".venv" / "bin" / "testpilot").exists()
    assert not (share / ".venv" / "marker").exists()


def test_a_second_installer_is_refused_while_one_runs(fake_home, stubs, share, tmp_path) -> None:  # noqa: F811
    marker = _old_environment(share / ".venv")
    (stubs / "uv").rename(stubs / "uv-stub")
    _write_stub(stubs / "uv", f"""\
        #!/bin/sh
        if [ "$1$SECOND" = venv ]; then
            SECOND=1 bash "{ROOT}/scripts/install.sh" > "{tmp_path}/second" 2>&1
            echo "exit $?" >> "{tmp_path}/second"
        fi
        exec "{stubs}/uv-stub" "$@"
        """)
    first = _run_installer(fake_home, stubs)
    second = (tmp_path / "second").read_text(encoding="utf-8")
    assert "Another installer is running. Nothing was changed." in second and "exit 1" in second
    assert first.returncode == 0, first.stderr
    assert not marker.exists()


@pytest.mark.parametrize("args, manifest", [(["--offline", "/nonexistent"], ""), ([], "/nonexistent")])
def test_a_run_that_cannot_collect_still_undoes_a_stopped_one(fake_home, stubs, share, args, manifest) -> None:  # noqa: F811
    _old_environment(share / ".venv.prev")
    result = _run_installer(fake_home, stubs, {"TESTPILOT_MANIFEST": manifest}, args)
    assert result.returncode != 0
    assert (share / ".venv" / "marker").read_text() == "old"


def test_a_checkout_of_an_older_installation_is_migrated(fake_home, stubs, share) -> None:  # noqa: F811
    _real_environments(stubs)
    (share / "src").mkdir(parents=True)
    result = _run_installer(fake_home, stubs)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (share / "src").exists()


def test_the_installer_runs_in_a_shell_that_activated_the_environment(fake_home, stubs, share) -> None:  # noqa: F811
    _real_environments(stubs)
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(share / ".venv")], check=True)
    result = _run_installer(fake_home, stubs, {"PATH": f"{stubs}:{share}/.venv/bin:{os.environ['PATH']}"})
    assert result.returncode == 0, result.stderr


def test_a_wrapper_that_cannot_be_written_puts_the_old_environment_back(fake_home, stubs, share) -> None:  # noqa: F811
    marker = _old_environment(share / ".venv")
    (fake_home / ".local" / "bin" / "testpilot").mkdir(parents=True)
    assert _run_installer(fake_home, stubs).returncode != 0
    assert marker.read_text() == "old"


@pytest.mark.parametrize("packaged, linked", [(True, True), (True, False), (False, False)])
def test_the_skill_folder_is_replaced_only_by_a_skill(fake_home, stubs, tmp_path, packaged, linked) -> None:  # noqa: F811
    package = tmp_path / "site" / "testpilot"
    (package / "_skills" / (SKILL if packaged else "other")).mkdir(parents=True)
    (package / "__init__.py").touch()
    if packaged:
        (package / "_skills" / SKILL / "SKILL.md").write_text("new", encoding="utf-8")
    _real_environments(stubs, tmp_path / "site")
    installed = fake_home / ".agents" / "skills" / SKILL
    installed.parent.mkdir(parents=True)
    own = tmp_path / "own-skill" if linked else installed
    own.mkdir()
    (own / "SKILL.md").write_text("own", encoding="utf-8")
    if linked:
        installed.symlink_to(own)
    result = _run_installer(fake_home, stubs)
    assert result.returncode == 0, result.stderr
    assert (installed / "SKILL.md").read_text() == ("new" if packaged else "own")
    assert not linked or (own / "SKILL.md").read_text() == "own"


@pytest.mark.parametrize("start, plugins", [("\ufeff", BLOCK_FORMS[0]), ("---\n", BLOCK_FORMS[1])])
def test_every_block_form_of_a_manifest_is_read(fake_home, stubs, gh_log, tmp_path, start, plugins) -> None:  # noqa: F811
    (tmp_path / "m.yaml").write_text(start + FORK + plugins, encoding="utf-8")
    result = _run_installer(fake_home, stubs, {"TESTPILOT_MANIFEST": str(tmp_path / "m.yaml")})
    assert result.returncode == 0, result.stderr
    assert _downloads(gh_log) == LISTED


@pytest.mark.parametrize("manifest", [
    *(FORK + plugins for plugins in (
        "plugins:\n  - {name: pa, repo: x/pa}\n", "plugins: [{name: pa, repo: x/pa}]\n", "plugins:\n  name: pa\n")),
    'core: {version: "1.0.0"}\n', 'core:\n  version : "1.0.0"\n', '{"core": {"version": "1.0.0"}}\n',
])
def test_a_manifest_form_the_installer_cannot_read_is_refused(fake_home, stubs, gh_log, tmp_path, manifest) -> None:  # noqa: F811
    (tmp_path / "m.yaml").write_text(manifest, encoding="utf-8")
    result = _run_installer(fake_home, stubs, {"TESTPILOT_MANIFEST": str(tmp_path / "m.yaml")})
    assert result.returncode != 0
    assert "not understood: " in result.stderr
    assert _downloads(gh_log) == []


def test_both_scripts_read_a_manifest_the_same_way() -> None:
    install, bundle = (
        re.search(r"^section, core, .*?^PY$", (ROOT / "scripts" / name).read_text(encoding="utf-8"), re.M | re.S)
        for name in ("install.sh", "build-bundle.sh")
    )
    assert install.group() == bundle.group()


@pytest.mark.parametrize("wanted", ["pa, pb", "pa pb"])
def test_a_space_in_the_list_leaves_no_plugin_out(fake_home, stubs, gh_log, tmp_path, wanted) -> None:  # noqa: F811
    (tmp_path / "m.yaml").write_text(FORK + BLOCK_FORMS[0], encoding="utf-8")
    result = _run_installer(fake_home, stubs, {"TESTPILOT_MANIFEST": str(tmp_path / "m.yaml")}, ["--plugins", wanted])
    assert result.returncode == 0, result.stderr
    assert _downloads(gh_log) == LISTED
    gh_log.unlink()
    assert _build_bundle(tmp_path, FORK + BLOCK_FORMS[0], "--plugins", wanted)[1] == LISTED


def test_only_the_plugins_that_were_asked_for_are_installed(fake_home, stubs, gh_log, tmp_path) -> None:  # noqa: F811
    (tmp_path / "m.yaml").write_text(
        FORK + "plugins:\n- name: pa\n  repo: x/pa\n- name: pab\n  repo: x/pab\n", encoding="utf-8")
    env = {"TESTPILOT_MANIFEST": str(tmp_path / "m.yaml"), "STUB_PLUGIN_API": "1.1"}
    assert _run_installer(fake_home, stubs, env, ["--plugins", "pab"]).returncode == 0
    assert _downloads(gh_log) == ["v1.0.0 someone/fork", "v9.9.9 x/pab"]
    part = _run_installer(fake_home, stubs, env, ["--plugins", "p"])
    assert "Plugin p is not in the install manifest. Nothing was changed." in part.stderr


def test_the_manifest_comes_from_the_ref_or_nothing_is_installed(fake_home, stubs, share, gh_log) -> None:  # noqa: F811
    _write_stub(stubs / "gh", f'#!/bin/sh\necho "$GH_TOKEN $*" >> "{gh_log}"\nexit 1\n')
    result = _run_installer(fake_home, stubs, {
        "TESTPILOT_MANIFEST": "", "TESTPILOT_REF": "v9.9.9", "GH_TOKEN": "other", "TESTPILOT_INSTALL_TOKEN": "own"})
    assert "Failed to fetch install-manifest.yaml" in result.stderr
    (asked,) = gh_log.read_text(encoding="utf-8").splitlines()
    assert asked.startswith("own api repos/hamanpaul/testpilot-core/contents/install-manifest.yaml?ref=v9.9.9 ")
    assert not (share / ".venv").exists()


def test_the_folders_can_be_chosen_and_the_command_keeps_its_arguments(fake_home, stubs, tmp_path) -> None:  # noqa: F811
    own = {f"TESTPILOT_{name}": str(tmp_path / name) for name in ("HOME", "BIN_DIR", "SKILLS_DIR")}
    assert _run_installer(fake_home, stubs, own).returncode == 0
    assert list(fake_home.iterdir()) == []
    _write_stub(tmp_path / "HOME" / ".venv" / "bin" / "testpilot", "#!/bin/sh\necho $#\n")
    done = subprocess.run([tmp_path / "BIN_DIR" / "testpilot", "run", "a b"], capture_output=True, text=True, check=True)
    assert done.stdout == "2\n"


@pytest.mark.parametrize("old, new, said", [
    ("", "", "Bundle checksum verification FAILED"),
    ("-cp", "-cp9", "Python version mismatch"),
    ("linux-", "linux-not_", "Architecture mismatch"),
])
def test_a_bundle_that_does_not_fit_changes_nothing(fake_home, stubs, share, tmp_path, old, new, said) -> None:  # noqa: F811
    """*said* is the guard's own text: parts of it are also in other messages and in the name of the bundle."""
    marker = _old_environment(share / ".venv")
    _write_stub(stubs / "python3", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    built, sums = test_installer.TestOfflineInstall()._make_bundle(tmp_path)
    bundle = built.rename(built.with_name(built.name.replace(old, new)))
    digest = sums.read_text(encoding="utf-8").split()[0] if old else "0" * 64
    Path(f"{bundle}.SHA256SUMS").write_text(f"{digest}  {bundle.name}\n", encoding="utf-8")
    result = _run_installer(fake_home, stubs, extra_args=["--offline", str(bundle)])
    assert result.returncode != 0 and said in result.stderr
    assert marker.exists()


def _wheel(folder: Path, name: str, version: str, files: dict[str, str], needs: str = "") -> None:
    info = f"{name}-{version}.dist-info"
    content = {
        **files,
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{needs}",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(folder / f"{name}-{version}-py3-none-any.whl", "w") as wheel:
        for path, text in content.items():
            wheel.writestr(path, text)
        wheel.writestr(f"{info}/RECORD", "".join(f"{path},,\n" for path in [*content, f"{info}/RECORD"]))


@pytest.mark.parametrize("activated", [False, True])
def test_without_uv_only_what_was_asked_for_is_installed(fake_home, share, tmp_path, activated) -> None:  # noqa: F811
    """With the real venv and pip: no pip afterwards, and setuptools because the plugin asks for it."""
    releases = tmp_path / "releases"
    entry = "[console_scripts]\ntestpilot = testpilot:main\n"
    _wheel(releases / "core", "testpilot_core", "1.0.0",
           {"testpilot/__init__.py": "def main(): pass\n", "testpilot_core-1.0.0.dist-info/entry_points.txt": entry})
    _wheel(releases / "pa", "pa", "2.0.0", {"pa.py": ""}, needs="Requires-Dist: setuptools\n")
    _wheel(releases, "setuptools", "999", {"setuptools.py": ""})
    tools = tmp_path / "tools"
    _write_stub(tools / "gh", f"""\
        #!/bin/sh
        while [ "$1" != --dir ]; do shift; done
        cp "{releases}/$(basename "$2" | sed s/^plugin-//)"/*.whl "$2"
        """)
    _write_stub(tools / "python3", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    if activated:
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(share / ".venv")], check=True)
    (tmp_path / "m.yaml").write_text(
        'core:\n  version: "1.0.0"\nplugins:\n  - name: pa\n    repo: x/pa\n    version: "2.0.0"\n', encoding="utf-8")
    result = _run_installer(fake_home, tools, {
        "TESTPILOT_MANIFEST": str(tmp_path / "m.yaml"), "PIP_NO_INDEX": "1", "PIP_FIND_LINKS": str(releases),
        "PYTHONPATH": "",  # only what was installed counts
        "PATH": f"{share}/.venv/bin:{tools}:/usr/bin:/bin" if activated else f"{tools}:/usr/bin:/bin",
    })
    assert result.returncode == 0, result.stdout + result.stderr
    (packages,) = (share / ".venv" / "lib").glob("python*/site-packages")
    assert sorted(found.name for found in packages.glob("*.dist-info")) == [
        "pa-2.0.0.dist-info", "setuptools-999.dist-info", "testpilot_core-1.0.0.dist-info"]


def _build_bundle(tmp_path: Path, manifest: str, *args: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Start build-bundle.sh with a gh that has no wheel of x/pb, so the script stops there at the latest."""
    tools = tmp_path / "tools"
    _write_stub(tools / "gh", f'#!/bin/sh\necho "$@" >> "{tmp_path}/gh.log"\ncase "$*" in *x/pb*) exit 1;; esac\n')
    _write_stub(tools / "pip", "#!/bin/sh\nexit 1\n")
    (tmp_path / "m.yaml").write_text(manifest, encoding="utf-8")
    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / "build-bundle.sh"), "--manifest", str(tmp_path / "m.yaml"), *args],
        cwd=tmp_path, env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    return result, _downloads(tmp_path / "gh.log")


@pytest.mark.parametrize("repo, taken", [("  repo: someone/fork\n", "someone/fork"), ("", "hamanpaul/testpilot-core")])
def test_the_bundle_takes_what_the_manifest_names(tmp_path, repo, taken) -> None:
    _, downloads = _build_bundle(tmp_path, FORK.replace("  repo: someone/fork\n", repo) + BLOCK_FORMS[0])
    assert downloads == [f"v1.0.0 {taken}", *LISTED[1:]]


def test_a_bundle_without_a_plugin_that_was_asked_for_is_not_built(tmp_path) -> None:
    result, downloads = _build_bundle(tmp_path, FORK + BLOCK_FORMS[0], "--plugins", "pa,nope@1.0")
    assert "Plugin nope is not in the install manifest. Bundle NOT produced." in result.stderr
    assert downloads == []


def test_the_bundle_holds_only_the_plugins_that_were_asked_for(tmp_path) -> None:
    assert _build_bundle(tmp_path, FORK + BLOCK_FORMS[0], "--plugins", "pa")[1] == LISTED[:2]


def test_a_release_is_never_marked_latest() -> None:
    """Installed 0.3.x update to whatever is "Latest", without looking at their plugins."""
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    creating = [line for line in workflow.splitlines() if "gh release create" in line]
    assert creating and all("--latest=false" in line for line in creating)
