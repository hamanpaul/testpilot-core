"""Record which core, plugin, cases and testbed a run really used."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import csv
from datetime import date
import hashlib
from importlib import metadata
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
from typing import Any

log = logging.getLogger(__name__)

_RUN_FOLDER = re.compile(r"(repeat-)?\d{8}T\d{12}")
# First digest of each package in this process: the code already imported.
_FIRST_SEEN: dict[Path, dict[str, str]] = {}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _skipped(parts: Sequence[str]) -> bool:
    """Bytecode, hidden files and the folders core writes for a run are not part of a package."""
    return any(part == "__pycache__" or part.startswith(".") or _RUN_FOLDER.fullmatch(part) for part in parts)


def _files(root: Path, distribution: Any = None) -> dict[str, Path]:
    """The files of a package by relative name. Raises for a folder that cannot be read."""
    if distribution is not None and root == Path(distribution.locate_file("")).resolve():
        # The plugin is a single module, so its folder also holds every other installed package.
        found = [root / item for item in distribution.files if not item.parts[0].endswith(".dist-info")]
    else:
        found = []
        for folder, subfolders, names in os.walk(root, onerror=_refuse):
            subfolders[:] = [name for name in subfolders if not _skipped([name])]
            found += [Path(folder, name) for name in names]
    named = {path.relative_to(root): path for path in found if path.is_file()}
    return {name.as_posix(): path for name, path in named.items() if not _skipped(name.parts)}


def _refuse(error: OSError) -> None:
    raise error


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def hash_files(root: Path, distribution: Any = None) -> dict[str, str]:
    """Digest every file of a package, keyed by its path relative to *root*."""
    return {name: _digest(path) for name, path in _files(root, distribution).items()}


def _combined(digests: Mapping[str, str]) -> str:
    return _sha256("\n".join(f"{name} {value}" for name, value in sorted(digests.items())).encode())


def _git(root: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    command = ["git", "-C", str(root), *args]
    return subprocess.run(command, env=env, capture_output=True, text=True, timeout=10, check=True).stdout


def git_state(root: Path) -> dict[str, Any]:
    """Tell committed, modified, untracked and not-in-git sources apart. Raises when git fails."""
    if not any((folder / ".git").exists() for folder in (root, *root.parents)):
        return {"state": "not_in_git"}
    tracked = set(_git(root, "ls-files", "-z", "--recurse-submodules", "--", ".").split("\0"))
    untracked = len(_files(root).keys() - tracked)
    if tracked == {""}:
        return {"state": "untracked"}
    status = ("status", "--porcelain", "--untracked-files=no", "--ignore-submodules=untracked", "--", ".")
    modified = len(_git(root, *status).splitlines())
    return {
        "state": "modified" if modified or untracked else "committed",
        "commit": _git(root, "rev-parse", "HEAD").strip(),
        "modified_files": modified,
        "untracked_files": untracked,
    }


def _install_kind(distribution: Any) -> str:
    if distribution is None:
        return "path"
    folder = json.loads(distribution.read_text("direct_url.json") or "{}").get("dir_info")
    if folder is None:
        return "wheel"
    return "editable" if folder.get("editable") else "folder"


def _record_mismatch(root: Path, distribution: Any, digests: Mapping[str, str]) -> list[str]:
    """Names under *root* that differ from, or are missing in, the wheel's RECORD."""
    expected: dict[str, str] = {}
    actual = {name: _urlsafe(value) for name, value in digests.items()}
    # Not distribution.files: from Python 3.12 on it leaves out the files that are missing.
    for listed, recorded, _size in csv.reader((distribution.read_text("RECORD") or "").splitlines()):
        item = PurePosixPath(listed)
        if not recorded or _skipped(item.parts):
            continue
        path = Path(distribution.locate_file(item)).resolve()
        name = (path.relative_to(root) if path.is_relative_to(root) else item).as_posix()
        expected[name] = recorded.partition("=")[2]
        if name not in actual and path.is_file():  # a second package of the same wheel, or its metadata
            actual[name] = _urlsafe(_digest(path))
    return sorted(
        name for name in {*expected, *actual}
        if not name.endswith(".pyc") and expected.get(name) != actual.get(name)
    )


def _urlsafe(hex_digest: str) -> str:
    import base64

    return base64.urlsafe_b64encode(bytes.fromhex(hex_digest)).rstrip(b"=").decode()


def describe_package(root: Path, distribution: Any, version: str) -> dict[str, Any]:
    """Describe one package. A part that cannot be collected says why.

    *version* is what the plugin says about itself; it counts only when nothing is installed.
    """
    root = root.resolve()
    entry: dict[str, Any] = {"version": str(version if distribution is None else distribution.version)}
    try:
        digests = hash_files(root, distribution)
        first = _FIRST_SEEN.setdefault(root, digests)
        entry.update(files=len(digests), sha256=_combined(first), install=_install_kind(distribution))
        if entry["install"] in ("wheel", "folder"):
            entry["record_mismatch"] = _record_mismatch(root, distribution, digests)
        else:
            entry["git"] = git_state(root)
    except Exception as exc:
        entry["error"] = type(exc).__name__
    return entry


def changed_files(root: Path, distribution: Any = None) -> list[str]:
    """Files that no longer match what this process first saw."""
    root = root.resolve()
    first, now = _FIRST_SEEN.get(root, {}), hash_files(root, distribution)
    return sorted(name for name in {*first, *now} if first.get(name) != now.get(name))


def case_digests(cases: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    return {
        str(case.get("id", "?")): _sha256(repr(case).encode("utf-8", "backslashreplace")) for case in cases
    }


def unfixed_reasons(packages: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Why the source of this run cannot be pinned down; empty when it can."""
    reasons = []
    for name, entry in packages.items():
        if "error" in entry:
            reasons.append(f"{name}: not collected ({entry['error']})")
        if entry.get("install") == "folder":  # pip builds from a folder and does not note its commit
            reasons.append(f"{name}: installed from a folder, commit unknown")
        if entry.get("record_mismatch"):
            reasons.append(f"{name}: installed files differ from the wheel")
        if entry.get("git", {}).get("state", "committed") != "committed":
            reasons.append(f"{name}: {entry['git']['state']}")
        if entry.get("changed_during_run"):
            reasons.append(f"{name}: changed during the run")
    return reasons


def core_distribution() -> Any:
    try:
        return metadata.distribution("testpilot-core")
    except metadata.PackageNotFoundError:
        return None


class Provenance:
    """Collects at the start of a round and compares again at the end."""

    def __init__(self, plugin: Any, distribution: Any) -> None:
        import testpilot
        from testpilot.api import API_VERSION

        self._sources = {"core": (Path(testpilot.__file__).parent, core_distribution())}
        plugin_root = getattr(plugin, "plugin_root", None)
        if plugin_root is not None:
            root = Path(plugin_root).resolve()
            while (root / "__init__.py").is_file() and (root.parent / "__init__.py").is_file():  # the class may lie in a sub package
                root = root.parent
            self._sources["plugin"] = (root, distribution)
        versions = {"core": "unknown", "plugin": getattr(plugin, "version", "")}
        self.packages = {name: describe_package(*source, versions[name]) for name, source in self._sources.items()}
        self.sdk = API_VERSION
        self.cases: dict[str, str] = {}

    def finish(self) -> dict[str, Any]:
        for name, source in self._sources.items():
            try:
                self.packages[name]["changed_during_run"] = changed_files(*source)
            except Exception as exc:
                self.packages[name]["error"] = type(exc).__name__
        return self.to_dict()

    def to_dict(self) -> dict[str, Any]:
        reasons = unfixed_reasons(self.packages)
        return {
            "source_fixed": not reasons,
            "reasons": reasons,
            "sdk": self.sdk,
            **self.packages,
            "cases": self.cases,
        }


def testbed_record(config: Any, plugin: Any, project_root: Path | None) -> dict[str, Any]:
    """Say which testbed file was read, whether it was staged, and how it was edited.

    Values can be secrets, so only the keys a plugin lists are copied.
    """
    from testpilot.core.testbed_bootstrap import PLUGIN_TESTBED_TEMPLATE, staged_from

    path, text = getattr(config, "path", None), getattr(config, "source_text", None)
    if text is None:
        if path is not None:  # only a file the caller named can be missing here
            log.warning("testbed file not found: %s; the run has no testbed", path)
        return {"path": None, "staged_for": None}
    path = Path(path)
    shown = path.name
    if project_root is not None and path.resolve().is_relative_to(Path(project_root).resolve()):
        shown = path.resolve().relative_to(Path(project_root).resolve()).as_posix()
    owner, body = staged_from(text)
    record: dict[str, Any] = {"path": shown, "sha256": _sha256(text.encode()), "staged_for": owner}
    template = Path(getattr(plugin, "plugin_root", "")) / PLUGIN_TESTBED_TEMPLATE
    if template.is_file():
        record["differs_from_template"] = body != template.read_text(encoding="utf-8")
    record["fields"] = {
        key: _lookup(config.raw, key) for key in getattr(plugin, "testbed_report_keys", ())
    }
    return record


def _lookup(data: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        if not isinstance(data, Mapping) or part not in data:
            return "<not set>"
        data = data[part]
    return data.isoformat() if isinstance(data, date) else data
