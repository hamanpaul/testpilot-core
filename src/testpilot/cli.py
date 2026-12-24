"""TestPilot CLI — command-line entry point."""

from __future__ import annotations

import functools
import importlib
import importlib.metadata
import json
import logging
import os
import re
import shutil
import signal
import site
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

import click

from testpilot import __version__
from testpilot._plain import Table
from testpilot.cli_support import (
    CliRegistrar,
    console,
    get_orchestrator,
    run_plugin_cases,
)
from testpilot.core.plugin_loader import PluginLoader
from testpilot.schema.case_schema import CaseValidationError

# Folder name in the wheel and below ~/.agents/skills/.
_SKILL_NAME = "testpilot-plugin-authoring"
_SKILL_HINT = "To write one, read the file that 'testpilot skill' names."


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------


def _git_run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
    """Run a git command and return the CompletedProcess result.

    Returns a sentinel result with returncode=127 and empty stdout/stderr if
    the git executable is not found, so callers never see a FileNotFoundError.
    """
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            **kwargs,
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(args=cmd, returncode=127, stdout="", stderr="")


def _source_ref_label() -> str:
    """Return a source-ref label '<ref>@<short-sha>' for the current checkout."""
    git_kwargs = {"cwd": str(Path(__file__).resolve().parents[2])}
    sha_result = _git_run(["git", "rev-parse", "--short", "HEAD"], **git_kwargs)
    short_sha = sha_result.stdout.strip() if sha_result.returncode == 0 else "unknown"

    # Prefer symbolic branch ref
    sym_result = _git_run(["git", "symbolic-ref", "--short", "HEAD"], **git_kwargs)
    if sym_result.returncode == 0:
        ref = sym_result.stdout.strip()
        return f"{ref}@{short_sha}"

    # Fall back to exact tag name
    tag_result = _git_run(["git", "describe", "--tags", "--exact-match", "HEAD"], **git_kwargs)
    if tag_result.returncode == 0:
        ref = tag_result.stdout.strip()
        return f"{ref}@{short_sha}"

    # Detached HEAD
    return f"commit@{short_sha}"


def _version_string() -> str:
    """Return the full version string including source ref."""
    return f"TestPilot {__version__} ({_source_ref_label()})"


def _plugin_version_lines() -> list[str]:
    """Return version lines for installed plugins; a broken plugin is listed as unknown."""
    entry_points = importlib.metadata.entry_points(group=PluginLoader.ENTRY_POINT_GROUP)
    lines: list[str] = []
    for entry_point in sorted(entry_points, key=lambda item: item.name):
        try:
            plugin_version = importlib.metadata.version(entry_point.dist.name)
        except Exception:
            plugin_version = "unknown"
        try:
            api_version = getattr(entry_point.load(), "api_version", None) or "unknown"
        except Exception:
            api_version = "unknown"
        lines.append(f"  plugin {entry_point.name} {plugin_version} (api {api_version})")
    return lines


# ---------------------------------------------------------------------------
# Pre-dispatch helpers: --update and --verify-install
# ---------------------------------------------------------------------------


def _get_skills_root() -> Path:
    """Return the agents skills directory, respecting TESTPILOT_SKILLS_DIR env var."""
    return Path(
        os.environ.get(
            "TESTPILOT_SKILLS_DIR",
            str(Path.home() / ".agents" / "skills"),
        )
    )


def _packaged_skill() -> Path | None:
    """The SKILL.md in the installed distribution. An editable installation has it there too."""
    try:
        core = importlib.metadata.distribution("testpilot-core")
    except importlib.metadata.PackageNotFoundError:
        return None
    path = Path(str(core.locate_file(f"testpilot/_skills/{_SKILL_NAME}/SKILL.md")))
    return path if path.is_file() else None


def _get_managed_src() -> Path:
    """Return the managed checkout source path, respecting TESTPILOT_HOME env var."""
    testpilot_home = os.environ.get(
        "TESTPILOT_HOME",
        str(Path.home() / ".local" / "share" / "testpilot"),
    )
    return Path(testpilot_home) / "src"


def _get_managed_venv() -> Path:
    """Return the managed virtualenv path, respecting TESTPILOT_HOME env var."""
    testpilot_home = os.environ.get(
        "TESTPILOT_HOME",
        str(Path.home() / ".local" / "share" / "testpilot"),
    )
    return Path(testpilot_home) / ".venv"


def _get_wrapper_path() -> Path:
    """Return the installed wrapper path, respecting TESTPILOT_BIN_DIR env var."""
    bin_dir = os.environ.get(
        "TESTPILOT_BIN_DIR",
        str(Path.home() / ".local" / "bin"),
    )
    return Path(bin_dir) / "testpilot"


# ---------------------------------------------------------------------------
# Install-verification helpers (Task 2.4)
# ---------------------------------------------------------------------------


def _check_wrapper(wrapper_path: Path, managed_venv: Path, _managed_src: Path) -> tuple[bool, str]:
    """The wrapper of a managed checkout exists and starts the managed venv."""
    if not wrapper_path.exists():
        return False, f"FAIL wrapper not found: {wrapper_path}"
    if str(managed_venv / "bin" / "testpilot") in wrapper_path.read_text(errors="replace"):
        return True, f"OK wrapper: {wrapper_path}"
    return False, f"FAIL wrapper does not reference managed venv {managed_venv}: {wrapper_path}"


def _check_console_script(managed_venv: Path, _managed_src: Path) -> tuple[bool, str]:
    """The console script of a managed checkout exists inside the managed venv."""
    script = managed_venv / "bin" / "testpilot"
    if script.exists():
        return True, f"OK console_script: {script}"
    return False, f"FAIL console_script not found: {script}"


def _check_skill_path(skills_root: Path, skill_name: str) -> tuple[bool, str]:
    """Check skill directory exists. Absence is a hard failure."""
    skill_path = skills_root / skill_name
    if skill_path.exists():
        return True, f"OK skill: {skill_path}"
    return False, f"MISSING skill: {skill_path}"


def _check_git_source(managed_src: Path) -> tuple[bool, str]:
    """Report git remote/ref/SHA for the managed checkout."""
    remote = _git_run(["git", "remote", "get-url", "origin"], cwd=str(managed_src))
    sha = _git_run(["git", "rev-parse", "--short", "HEAD"], cwd=str(managed_src))
    ref = _git_run(["git", "symbolic-ref", "--short", "HEAD"], cwd=str(managed_src))
    remote_url = remote.stdout.strip() if remote.returncode == 0 else "unknown"
    short_sha = sha.stdout.strip() if sha.returncode == 0 else "unknown"
    branch = ref.stdout.strip() if ref.returncode == 0 else "detached"
    return True, f"OK git_source: {remote_url} ({branch}@{short_sha})"


def _check_version_mirrors(managed_src: Path) -> tuple[bool, str]:
    """Check VERSION, pyproject.toml, and __init__.py version alignment.

    Misalignment is a hard failure.
    """
    versions: dict[str, str] = {}

    version_file = managed_src / "VERSION"
    if version_file.exists():
        versions["VERSION"] = version_file.read_text(encoding="utf-8").strip()

    pyproject_file = managed_src / "pyproject.toml"
    if pyproject_file.exists():
        try:
            data = tomllib.loads(pyproject_file.read_text(encoding="utf-8"))
            project = data["project"]
            if "version" in project.get("dynamic", []):
                # Dynamic version is sourced from the hatch version path
                # (e.g. the VERSION file); mirror tests/test_version_metadata.py
                # and scripts/check_release_version.py rather than reading a
                # static project.version that does not exist.
                version_path = data["tool"]["hatch"]["version"]["path"]
                versions["pyproject.toml"] = (
                    (managed_src / version_path).read_text(encoding="utf-8").strip()
                )
            else:
                versions["pyproject.toml"] = project["version"]
        except (KeyError, tomllib.TOMLDecodeError, OSError) as exc:
            return False, f"FAIL version_mirrors metadata errors: pyproject.toml unreadable: {exc}"

    init_file = managed_src / "src" / "testpilot" / "__init__.py"
    if init_file.exists():
        m = re.search(
            r'__version__\s*=\s*["\']([^"\']+)',
            init_file.read_text(encoding="utf-8"),
        )
        if m:
            versions["__init__.py"] = m.group(1)

    if not versions:
        return True, "SKIP version_mirrors (no version files found in managed checkout)"

    unique = set(versions.values())
    if len(unique) > 1:
        return False, f"FAIL version_mirrors misaligned: {versions}"

    version = next(iter(unique))
    return True, f"OK version_mirrors: all at {version}"


def _managed_plugin_entry_points(managed_src: Path) -> list[importlib.metadata.EntryPoint]:
    """The plugins that the pyproject.toml of a managed checkout declares."""
    try:
        data = tomllib.loads((managed_src / "pyproject.toml").read_text(encoding="utf-8"))
        declared = data["project"]["entry-points"][PluginLoader.ENTRY_POINT_GROUP]
    except (OSError, tomllib.TOMLDecodeError, KeyError):
        return []
    return [
        importlib.metadata.EntryPoint(name, value, PluginLoader.ENTRY_POINT_GROUP)
        for name, value in declared.items()
        if not name.startswith("_")
    ]


def _editable_distribution_root(distribution: Any) -> Path | None:
    """Return a local PEP 610 source root only for an explicitly editable install."""
    direct_url = json.loads(distribution.read_text("direct_url.json") or "{}")
    if direct_url.get("dir_info", {}).get("editable") is not True:
        return None
    return Path(url2pathname(urlparse(direct_url["url"]).path)).resolve()


def _plugin_module_is_owned_by_entry_point(
    plugin: object, entry_point: Any, *, import_root: Path | None
) -> bool:
    """Verify shim and Plugin class origins by checkout, RECORD, or editable root."""
    names = {entry_point.value.partition(":")[0].strip(), type(plugin).__module__}
    files = [getattr(sys.modules.get(name), "__file__", None) for name in names]
    if not all(files):
        return False
    origins = {Path(file).resolve() for file in files}
    if import_root is None:
        distribution = entry_point.dist
        if origins <= {Path(distribution.locate_file(file)).resolve() for file in distribution.files or ()}:
            return True
        import_root = _editable_distribution_root(distribution)
    return import_root is not None and all(
        origin.is_relative_to(import_root.resolve()) for origin in origins
    )


def _plugin_health_rows(name: str, checks: object) -> list[tuple[bool, str]]:
    """Accept only the documented (bool, str) rows from a plugin's verify_install()."""
    if not isinstance(checks, list):
        return [(False, f"FAIL plugin_health {name}: verify_install must return a list of (bool, str) checks")]
    return [
        check
        if isinstance(check, tuple) and len(check) == 2
        and isinstance(check[0], bool) and isinstance(check[1], str)
        else (False, f"FAIL plugin_health {name}: invalid check row {index}")
        for index, check in enumerate(checks)
    ]


def _modules_of(packages: set[str], modules: dict[str, Any]) -> dict[str, Any]:
    return {name: module for name, module in modules.items() if name.partition(".")[0] in packages}


def _check_plugin_health_entry_points(
    entry_points: list[Any], *, import_root: Path | None = None
) -> list[tuple[bool, str]]:
    """Run plugin-owned install checks while preserving the caller's imports."""
    try:
        loader = PluginLoader.from_entry_points(entry_points)
    except ValueError as exc:
        return [(False, f"FAIL plugin_health: invalid entry-point configuration ({type(exc).__name__})")]

    checks: list[tuple[bool, str]] = []
    for entry_point in sorted(entry_points, key=lambda item: item.name):
        name = entry_point.name
        root = str(import_root or entry_point.dist.locate_file(""))
        saved_modules, saved_path = dict(sys.modules), list(sys.path)
        packages = {entry_point.value.partition(":")[0].strip().partition(".")[0]}
        # The plugin's own distribution goes first, so no other copy can stand in for it.
        for loaded in _modules_of(packages, sys.modules):
            del sys.modules[loaded]
        sys.path[:] = [root] + [path for path in saved_path if path != root]
        importlib.invalidate_caches()
        try:
            plugin = loader.load(name)
            packages.add(type(plugin).__module__.partition(".")[0])
            if _plugin_module_is_owned_by_entry_point(plugin, entry_point, import_root=import_root):
                checks += _plugin_health_rows(name, plugin.verify_install())
            else:
                checks.append((False, f"FAIL plugin_health {name}: module ownership could not be verified"))
        except Exception as exc:
            checks.append((False, f"FAIL plugin_health {name}: check failed ({type(exc).__name__})"))
        finally:
            for loaded in _modules_of(packages, sys.modules):
                del sys.modules[loaded]
            sys.modules.update(_modules_of(packages, saved_modules))
            sys.path[:] = saved_path
            importlib.invalidate_caches()
    return checks


def _check_plugin_health(managed_src: Path) -> list[tuple[bool, str]]:
    """Collect install-health checks exposed by the plugins of a managed checkout."""
    return _check_plugin_health_entry_points(
        _managed_plugin_entry_points(managed_src), import_root=managed_src
    )


def _check_installed_plugin_health() -> list[tuple[bool, str]]:
    """Collect install-health checks from the installed plugin entry points."""
    return _check_plugin_health_entry_points(
        list(importlib.metadata.entry_points(group=PluginLoader.ENTRY_POINT_GROUP))
    )


# ---------------------------------------------------------------------------
# Wheel-mode verify-install (Task 5)
# ---------------------------------------------------------------------------


def _verify_install_wheel_mode(probe: dict) -> list[tuple[bool, str]]:
    """Pure function: build (ok, message) rows from a probe dict.

    No IO — callers supply the probe dict (real or test fixture).
    Exit-code decision is left to the caller: nonzero iff any ok is False.
    """
    rows: list[tuple[bool, str]] = []

    # Core importability
    core_version = probe.get("core_version")
    if not core_version:
        rows.append((False, "FAIL core: testpilot-core not importable"))
    else:
        rows.append((True, f"OK core: testpilot-core {core_version}"))

    # Plugin entry points
    for plugin in probe.get("plugins", []):
        name = plugin.get("name", "<unknown>")
        version = plugin.get("version", "?")
        api = plugin.get("api", "?")
        if plugin.get("loads"):
            rows.append((True, f"OK plugin: {name} {version} (api {api})"))
        else:
            error = plugin.get("error", "unknown error")
            # Use the captured error TYPE in the message rather than always
            # claiming "api-incompatible"; only IncompatiblePluginError is an
            # actual API-version mismatch.
            if error == "IncompatiblePluginError":
                rows.append((False, f"FAIL plugin: {name} api-incompatible ({error})"))
            else:
                rows.append((False, f"FAIL plugin: {name} failed to load ({error})"))

    # wrapper_ok — mismatch is a WARN
    if not probe.get("wrapper_ok", True):
        rows.append((True, "WARN wrapper does not resolve to managed venv"))

    # packaged skill — absence is a WARN
    if not probe.get("skill_packaged", True):
        rows.append((True, f"WARN packaged skill {_SKILL_NAME} missing"))

    # stray import — present is a WARN
    stray = probe.get("stray_import")
    if stray:
        rows.append((True, f"WARN testpilot importable outside managed venv: {stray}"))

    return rows


def _system_python_outside(venv_bin: Path) -> str | None:
    """Resolve a python interpreter that is NOT inside the managed venv.

    The managed venv's own python always finds the managed testpilot and
    therefore can never detect a genuine stray install.
    """
    venv_bin = Path(venv_bin).resolve()
    for found in (shutil.which("python3"), shutil.which("python"), "/usr/bin/python3"):
        python = Path(found or "").resolve()
        if found and python.exists() and venv_bin not in python.parents:
            return str(python)
    return None


def _stray_testpilot() -> str | None:
    """The folder where a python outside the managed venv finds testpilot, if it does."""
    python = _system_python_outside(_get_managed_venv() / "bin")
    if python is None:
        return None
    try:
        result = subprocess.run(
            [python, "-c", "import os, testpilot; print(os.path.dirname(testpilot.__file__))"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = result.stdout.strip()
    if result.returncode != 0 or Path(found).resolve() == Path(__file__).resolve().parent:
        return None
    return found


def _probe_wheel_install() -> dict:
    """Gather real installation data for wheel-mode verify-install.

    Returns a probe dict compatible with _verify_install_wheel_mode.
    """
    try:
        core_version = importlib.metadata.version("testpilot-core")
    except importlib.metadata.PackageNotFoundError:
        core_version = None

    plugins: list[dict] = []
    for ep in importlib.metadata.entry_points(group=PluginLoader.ENTRY_POINT_GROUP):
        row = {"name": ep.name, "version": ep.dist.version, "loads": True}
        try:
            row["api"] = PluginLoader.from_entry_points([ep]).load(ep.name).api_version
        except Exception as exc:
            row.update(loads=False, error=type(exc).__name__)
        plugins.append(row)

    wrapper = _get_wrapper_path()
    return {
        "core_version": core_version,
        "plugins": plugins,
        # no wrapper in wheel mode is fine
        "wrapper_ok": not wrapper.exists()
        or str(_get_managed_venv()) in wrapper.read_text(errors="replace"),
        "skill_packaged": _packaged_skill() is not None,
        "stray_import": _stray_testpilot(),
    }


def _handle_verify_install() -> None:
    """Handle --verify-install pre-dispatch: report deployment health."""
    managed_src = _get_managed_src()
    if managed_src.exists():  # a managed git checkout, the layout before wheels
        managed_venv = _get_managed_venv()
        checks = [
            (True, f"OK checkout: {managed_src}"),
            _check_wrapper(_get_wrapper_path(), managed_venv, managed_src),
            _check_console_script(managed_venv, managed_src),
            _check_skill_path(_get_skills_root(), _SKILL_NAME),
            _check_git_source(managed_src),
            _check_version_mirrors(managed_src),
            *_check_plugin_health(managed_src),
        ]
    else:
        checks = [*_verify_install_wheel_mode(_probe_wheel_install()), *_check_installed_plugin_health()]

    for _ok, message in checks:
        console.print(message)
    if not all(ok for ok, _message in checks):
        raise SystemExit(1)
    console.print("verify-install: all checks passed")


@dataclass
class ReconcilePlan:
    to_install: set[str]
    to_uninstall: set[str]


def _reconcile_plan(installed: set[str], manifest: set[str]) -> ReconcilePlan:
    return ReconcilePlan(to_install=manifest - installed, to_uninstall=installed - manifest)


def _probe_installed_plugins() -> set[str]:
    """Return the set of plugin names currently installed in the managed environment."""
    return {ep.name for ep in importlib.metadata.entry_points(group=PluginLoader.ENTRY_POINT_GROUP)}


def _packaged_file(name: str, original: str) -> Path:
    """A file the wheel carries in ``testpilot/_install/``; a checkout only has the original."""
    package = Path(__file__).resolve().parent
    packaged = package / "_install" / name
    return packaged if packaged.is_file() else package.parents[1] / original


def _packaged_manifest_path() -> Path:
    return _packaged_file("install-manifest.yaml", "install-manifest.yaml")


def _resolve_manifest(ref):
    """Load the packaged install-manifest.yaml; None when it cannot be read.

    It must NEVER return an empty manifest instead: the reconcile step would read
    that as "no plugins" and uninstall every installed plugin (the C1 destructive bug).

    NOTE: the manifest at ``ref`` is fetched by scripts/install.sh, not here.
    """
    from testpilot.install.manifest import load_manifest

    try:
        return load_manifest(_packaged_manifest_path())
    except Exception:
        return None


def _run_installer(env: dict[str, str]) -> int:
    """Run the packaged install.sh with ``env`` overlaid and wait for its end.

    Ctrl-C reaches install.sh too, and it then puts the old environment back.
    ``subprocess.run`` would kill it 0.25 s later, in the middle of that, so Python
    ignores the signal here. Not with SIG_IGN: the child would inherit that.
    """
    installer = _packaged_file("install.sh", "scripts/install.sh")
    previous = signal.signal(signal.SIGINT, lambda _signal, _frame: None)
    try:
        return subprocess.run(["bash", str(installer)], env={**os.environ, **env}).returncode
    finally:
        signal.signal(signal.SIGINT, previous)


def _managed_venv_python(managed_venv: Path) -> Path | None:
    """Locate the interpreter belonging to the managed virtual environment."""
    candidates = (
        managed_venv / "bin" / "python",
        managed_venv / "Scripts" / "python.exe",
    )
    return next((path for path in candidates if path.is_file()), None)


def _verify_after_update(*, runner=None) -> bool:
    """Run the updated managed install's verifier in a fresh isolated process."""
    managed_venv = _get_managed_venv()
    python = _managed_venv_python(managed_venv)
    if python is None:
        print(
            f"Post-update verify-install could not find managed Python under {managed_venv}.",
            file=sys.stderr,
        )
        return False

    if runner is None:
        runner = subprocess.run
    command = [str(python), "-I", "-m", "testpilot.cli", "--verify-install"]
    try:
        result = runner(
            command,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception as exc:
        print(
            f"Post-update verify-install could not run ({type(exc).__name__}).",
            file=sys.stderr,
        )
        return False

    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return result.returncode == 0


def _handle_update(ref, *, runner=None, installer=None, verifier=None) -> int:
    """Handle --update pre-dispatch: run the packaged installer again.

    The installer fetches the current manifest (at ``ref`` when given), builds a new
    environment beside the old one and puts the old one back when anything fails, so a
    failed update leaves the previous installation in place.
    """
    managed_venv = _get_managed_venv()

    if not managed_venv.exists():
        print(
            "No managed testpilot installation found at "
            f"{managed_venv}.\n"
            "Run the installer first: curl -fsSL <url> | bash",
            file=sys.stderr,
        )
        sys.exit(1)

    # An unreadable manifest must never lead to uninstalling every plugin.
    manifest = _resolve_manifest(ref)
    if manifest is None:
        print(
            "Could not resolve the install manifest; refusing to modify the "
            "installation. No plugins were changed.",
            file=sys.stderr,
        )
        sys.exit(1)

    # The packaged manifest is as old as this installation, so it is not passed on.
    before = managed_venv.stat().st_ino
    if (installer or _run_installer)({"TESTPILOT_REF": ref or ""}) != 0:
        if managed_venv.exists() and managed_venv.stat().st_ino == before:
            print("Update failed; the previous installation was kept.", file=sys.stderr)
        else:
            print("Update failed after it had changed the installation; run the installer again.", file=sys.stderr)
        sys.exit(1)

    # The installer never drops a plugin silently, so the command itself has none to remove.
    if runner is not None:
        plan = _reconcile_plan(
            installed=_probe_installed_plugins(), manifest={p.name for p in manifest.plugins}
        )
        for plugin_name in plan.to_uninstall:
            runner(["uninstall", "-y", plugin_name])

    if not (verifier or _verify_after_update)():
        print("The updated installation did not pass verify-install.", file=sys.stderr)
        sys.exit(1)

    print("Update complete.")
    return 0


def _detect_legacy_installs(probe: dict) -> list[str]:
    """Pure function: map detected legacy install shapes to action keys.

    Args:
        probe: dict with keys:
            - user_site_testpilot: bool - testpilot dist-info found in user site-packages
            - pipx_testpilot: bool - testpilot found in pipx list
            - legacy_src: bool - ~/.local/share/testpilot/src exists

    Returns:
        list of action keys: uninstall_user_site, uninstall_pipx, remove_legacy_src
    """
    actions = []
    if probe.get("user_site_testpilot"):
        actions.append("uninstall_user_site")
    if probe.get("pipx_testpilot"):
        actions.append("uninstall_pipx")
    if probe.get("legacy_src"):
        actions.append("remove_legacy_src")
    return actions


def _probe_legacy_installs() -> dict:
    """Best-effort probe of legacy install shapes, for _detect_legacy_installs()."""
    try:
        listed = subprocess.run(["pipx", "list", "--short"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        listed = ""
    return {
        "user_site_testpilot": any(Path(site.getusersitepackages()).glob("testpilot*.dist-info")),
        "pipx_testpilot": "testpilot" in listed,
        "legacy_src": _get_managed_src().exists(),
    }


def _handle_install_migrate(*, probe=None, runner=None, remover=None) -> int:
    """Detect legacy install shapes and migrate them to the wheel model.

    Conservative + best-effort. Actions:
      - uninstall_user_site: `python -m pip uninstall -y testpilot testpilot-core`
        using a NON-managed interpreter so it targets the user/system site.
      - uninstall_pipx: `pipx uninstall testpilot` / `testpilot-core`.
      - remove_legacy_src: remove ~/.local/share/testpilot/src (NOT the venv).
    After acting, WARN if `testpilot` still resolves outside the managed venv.
    """
    if probe is None:
        probe = _probe_legacy_installs()
    if runner is None:
        runner = subprocess.run
    if remover is None:
        remover = functools.partial(shutil.rmtree, ignore_errors=True)

    actions = _detect_legacy_installs(probe)
    if not actions:
        print("No legacy testpilot installs detected; nothing to migrate.")
        return 0

    for action in actions:
        if action == "uninstall_user_site":
            system_python = _system_python_outside(_get_managed_venv() / "bin") or "python3"
            runner([system_python, "-m", "pip", "uninstall", "-y", "testpilot", "testpilot-core"])
        elif action == "uninstall_pipx":
            runner(["pipx", "uninstall", "testpilot"])
            runner(["pipx", "uninstall", "testpilot-core"])
        else:
            remover(_get_managed_src())

    stray = _stray_testpilot()
    if stray:
        print(f"WARN: testpilot still importable outside the managed venv: {stray}", file=sys.stderr)

    print("Legacy migration complete.")
    return 0


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _duration(_ctx: click.Context, _param: click.Parameter, value: str | None) -> float | None:
    from testpilot.core.repeat import parse_duration

    try:
        return None if value is None else parse_duration(value)
    except ValueError as exc:
        raise click.BadParameter(str(exc)) from exc


def _run_options(command):
    """The options ``run`` and path mode share."""
    for option in (
        click.option("--stop-on-fail", is_flag=True, help="Stop after the first round with a FailTest."),
        click.option("--duration", callback=_duration, help="Start new rounds until this much time has passed, e.g. 90s, 45m, 12h."),
        click.option("--repeat", type=click.IntRange(min=1), help="Run this many rounds."),
        click.option("--case", "case_ids", multiple=True, help="Specific case IDs to run."),
    ):
        command = option(command)
    return command


def _print_version(ctx: click.Context, _param: click.Parameter, value: bool) -> None:
    """Click callback: print source-ref-aware version string and exit."""
    if not value or ctx.resilient_parsing:
        return
    click.echo(_version_string())
    for line in _plugin_version_lines():
        click.echo(line)
    ctx.exit()


def _looks_like_plugin_path(token: str) -> bool:
    """Whether *token* should be read as a plugin-project path, not a command.

    Deliberately conservative: a registered command name always wins (checked
    by the caller), and a bare word is only treated as a path when a directory
    of that name actually exists in the working directory.
    """
    if not token or token.startswith("-"):
        return False
    if token.startswith(("~", ".")) or "/" in token or os.sep in token:
        return True
    return Path(token).is_dir()


def _plugin_path_command(ctx: click.Context, path: str) -> tuple[str, click.Command]:
    """Load the plugin project at *path* and return its CLI command.

    Path mode aims for full parity with registry mode: the plugin's own
    ``register_cli`` command (with its own options) is what runs, so
    ``testpilot <path> --flag`` behaves exactly like ``testpilot <name> --flag``.
    The loaded instance is registered as a loader override first, because the
    plugin's command re-resolves itself by name and must reach *this* copy.

    The override is process-wide, so it is scoped to *ctx* and cleared when the
    context closes — success or failure. Leaving it registered would let a
    later resolution of the same name return a stale instance from a previous
    invocation, which in-process hosts (and the test suite) hit immediately.
    """
    from testpilot.core.plugin_base import IncompatiblePluginError
    from testpilot.core.plugin_project import PluginProjectError, load_plugin_project

    try:
        name, plugin = load_plugin_project(path)
    except (PluginProjectError, IncompatiblePluginError) as exc:
        raise click.UsageError(str(exc)) from exc

    PluginLoader.register_override(name, plugin)
    ctx.call_on_close(PluginLoader.clear_overrides)

    staging = click.Group()
    try:
        plugin.register_cli(CliRegistrar(staging))
    except Exception as exc:
        raise click.UsageError(
            f"plugin {name!r} failed to register its CLI: {exc}"
        ) from exc

    command = staging.commands.get(name)
    if command is not None:
        return name, command

    # The plugin exposes no command of its own; fall back to the generic run
    # path so path mode still executes its cases.
    @click.command(name)
    @_run_options
    @click.pass_context
    def _fallback_run(ctx: click.Context, **options: object) -> None:
        """Run this plugin's cases (plugin declares no CLI of its own)."""
        run_plugin_cases(ctx, name, **options)

    return name, _fallback_run


class PluginPathGroup(click.Group):
    """Root group that also accepts a plugin-project path as the command."""

    def resolve_command(
        self, ctx: click.Context, args: list[str]
    ) -> tuple[str | None, click.Command | None, list[str]]:
        if args and args[0] not in self.commands and _looks_like_plugin_path(args[0]):
            name, command = _plugin_path_command(ctx, args[0])
            return name, command, args[1:]
        return super().resolve_command(ctx, args)


@click.group(invoke_without_command=True, cls=PluginPathGroup)
@click.option(
    "--version",
    is_eager=True,
    expose_value=False,
    is_flag=True,
    callback=_print_version,
    help="Show version and exit.",
)
@click.option("-v", "--verbose", is_flag=True, help="Enable debug logging.")
@click.option(
    "--root",
    type=click.Path(exists=True, file_okay=False),
    default=None,
    help="Project root directory.",
)
@click.option(
    "--update",
    "update_ref",
    default=None,
    is_eager=True,
    expose_value=True,
    metavar="REF",
    help=(
        "Install what install-manifest.yaml names at the git REF (default: main), "
        "then exit."
    ),
    is_flag=False,
    flag_value="main",
)
@click.option(
    "--verify-install",
    "verify_install",
    is_flag=True,
    default=False,
    is_eager=True,
    expose_value=True,
    help="Report managed install health and exit.",
)
@click.pass_context
def main(
    ctx: click.Context,
    verbose: bool,
    root: str | None,
    update_ref: str | None,
    verify_install: bool,
) -> None:
    """TestPilot — plugin-based test automation and verification framework.

    \b
    A plugin can be selected two ways:
      testpilot <PLUGIN_NAME> [ARGS]...  registry mode — an installed plugin
                                         that registers a command of its own;
                                         'testpilot run <PLUGIN_NAME>' works
                                         for every installed plugin
      testpilot <PLUGIN_PATH> [ARGS]...  path mode — a plugin project directory
                                         (the one holding pyproject.toml with a
                                         testpilot.plugins entry point); runs
                                         without installing it, e.g.
                                         testpilot /path/to/plugin

    Both forms dispatch to the same plugin-owned command, so plugin options
    apply identically. PLUGIN_PATH may be absolute or relative; a registered
    command always takes precedence over a same-named directory.

    To write a plugin, read the file that 'testpilot skill' names.
    """
    # Pre-dispatch: --update and --verify-install run before normal routing.
    if update_ref is not None:
        _handle_update(update_ref)
        ctx.exit(0)
    if verify_install:
        _handle_verify_install()
        ctx.exit(0)

    _setup_logging(verbose)
    ctx.ensure_object(dict)
    ctx.obj["root"] = Path(root) if root is not None else Path.cwd()

    # When invoked without a subcommand (and no pre-dispatch flags), show help.
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())
        ctx.exit(0)

    ctx.obj["provider_config"] = None


@main.command("list-plugins")
@click.pass_context
def list_plugins(ctx: click.Context) -> None:
    """List available test plugins."""
    orch = get_orchestrator(ctx)
    names = orch.discover_plugins()
    if not names:
        console.print(f"[yellow]No plugins found.[/yellow] {_SKILL_HINT}")
        return
    table = Table(title="Available Plugins")
    table.add_column("Name", style="cyan")
    table.add_column("Status", style="green")
    for name in names:
        try:
            plugin = orch.loader.load(name)
            cases = plugin.discover_cases()
            version = getattr(orch.loader.distribution_of(name), "version", plugin.version)
            table.add_row(name, f"v{version} ({len(cases)} cases)")
        except Exception as e:
            table.add_row(name, f"[red]error: {e}[/red]")
    console.print(table)


@main.command("list-cases")
@click.argument("plugin_name")
@click.pass_context
def list_cases(ctx: click.Context, plugin_name: str) -> None:
    """List test cases for a plugin."""
    orch = get_orchestrator(ctx, plugin_name)
    try:
        cases = orch.list_cases(plugin_name)
    except CaseValidationError as exc:
        raise click.UsageError(str(exc)) from exc
    if not cases:
        console.print(f"[yellow]No cases found for plugin '{plugin_name}'.[/yellow]")
        return
    table = Table(title=f"Cases: {plugin_name}")
    table.add_column("ID", style="cyan")
    table.add_column("Name")
    table.add_column("Steps", justify="right")
    for case in cases:
        table.add_row(
            case.get("id", "?"),
            case.get("name", "?"),
            str(len(case.get("steps", []))),
        )
    console.print(table)

@main.command("run")
@click.argument("plugin_name")
@_run_options
@click.pass_context
def run_tests(ctx: click.Context, plugin_name: str, **options: object) -> None:
    """Run tests for a plugin."""
    run_plugin_cases(ctx, plugin_name, **options)


@main.command("skill")
def skill() -> None:
    """Print the path of the guide for writing a plugin."""
    path = _packaged_skill()
    if path is None:
        raise click.ClickException("the skill is not part of this installation")
    click.echo(path)


@main.command("agent-check")
@click.argument("cli")
@click.pass_context
def agent_check(ctx: click.Context, cli: str) -> None:
    """Try an agent CLI once in the sandbox, with your own login.

    Passing means that this version, model and effort may repair a broken
    environment. No setting is changed; the lines to add are printed.
    """
    from testpilot.takeover import agents

    audit_file = Path.cwd() / f"agent-check-{cli}.json"
    try:
        result, passed = agents.check(cli, audit_file)
    except agents.AgentSettingsError as exc:
        raise click.UsageError(str(exc)) from exc
    click.echo(f"audit: {audit_file}")
    if not passed:
        why = result.audit["detail"] or ("the tool was not called with the right code" if result.completed else "")
        click.echo(f"failed: {result.end_reason}" + (f": {why}" if why else ""))
        ctx.exit(1)
    exact = " ".join(result.audit[key] for key in ("version", "model", "effort"))
    click.echo(f"ok: {cli} {exact}\nto enable it, put this in {agents.settings_path()}:\n")
    click.echo(f"use: {cli}\n{cli}:\n  qualified: [\"{exact}\"]")


def _register_plugins(root: click.Group) -> None:
    """Register installed plugin CLI commands without letting one plugin break the CLI."""
    from testpilot.core.plugin_loader import PluginLoader

    loader = PluginLoader(Path())
    registrar = CliRegistrar(root)
    for name in loader.discover():
        commands_before = dict(root.commands)
        try:
            loader.load(name).register_cli(registrar)
            replaced = sorted(
                command_name
                for command_name, command in commands_before.items()
                if root.commands.get(command_name) is not command
            )
            if replaced:
                raise RuntimeError(
                    "plugin attempted to replace existing command(s): "
                    f"{', '.join(replaced)}"
                )
        except Exception as exc:
            root.commands.clear()
            root.commands.update(commands_before)
            click.echo(f"WARN: skipped plugin '{name}' CLI: {exc}", err=True)


@main.command("install-doctor")
@click.option(
    "--manifest",
    "manifest_path",
    default=None,
    type=click.Path(),
    help="Path to install-manifest.yaml (default: install-manifest.yaml in CWD).",
)
def install_doctor(manifest_path: str | None) -> None:
    """Check manifest plugin API-compat against installed core SDK version."""
    from testpilot.api import API_VERSION
    from testpilot.install.compat import manifest_compat_report
    from testpilot.install.manifest import load_manifest

    path = Path(manifest_path) if manifest_path else Path.cwd() / "install-manifest.yaml"
    m = load_manifest(path)
    pairs = [(p.name, p.api_version) for p in m.plugins]
    rep = manifest_compat_report(API_VERSION, pairs)
    for failure in rep.failures:
        click.echo(failure)
    if not rep.ok:
        raise SystemExit(1)
    click.echo("manifest compatible")


@main.command("install-migrate", hidden=True)
def install_migrate() -> None:
    """(hidden) Migrate a legacy user-site / pipx / git-checkout install to the wheel model."""
    raise SystemExit(_handle_install_migrate())


# Plugin CLI commands are install-time registrations from this checkout.
# Runtime --root selects project data, not the command registration source.
_register_plugins(main)


if __name__ == "__main__":
    main()
