"""Record which core, plugin, cases and testbed a run really used."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
from importlib import metadata
import json
from pathlib import Path
import subprocess
from typing import Any

_SKIP_DIRS = {"__pycache__", "reports"}
# First digest of each package in this process: the code already imported.
_FIRST_SEEN: dict[Path, dict[str, str]] = {}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hash_files(root: Path) -> dict[str, str]:
    """Digest every file of a package, keyed by its path relative to *root*."""
    digests: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        parts = path.relative_to(root).parts
        if any(part in _SKIP_DIRS or part.startswith(".") for part in parts):
            continue
        if path.is_file():
            digests["/".join(parts)] = _sha256(path.read_bytes())
    return digests


def _combined(digests: Mapping[str, str]) -> str:
    return _sha256("\n".join(f"{name} {value}" for name, value in sorted(digests.items())).encode())


def _git(root: Path, *args: str) -> str | None:
    command = ["git", "-C", str(root), *args]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def git_state(root: Path) -> dict[str, Any]:
    """Tell committed, modified, untracked and not-in-git sources apart."""
    if _git(root, "rev-parse", "--is-inside-work-tree") is None:
        return {"state": "not_in_git"}
    status = _git(root, "status", "--porcelain", "--untracked-files=all", "--", ".")
    if not _git(root, "ls-files", "--", "."):
        return {"state": "untracked"}
    lines = (status or "").splitlines()
    return {
        "state": "modified" if lines else "committed",
        "commit": (_git(root, "rev-parse", "HEAD") or "").strip(),
        "modified_files": sum(not line.startswith("??") for line in lines),
        "untracked_files": sum(line.startswith("??") for line in lines),
    }


def _install_kind(distribution: Any) -> str:
    if distribution is None:
        return "path"
    direct = json.loads(distribution.read_text("direct_url.json") or "{}")
    return "editable" if direct.get("dir_info", {}).get("editable") else "wheel"


def _record_mismatch(root: Path, distribution: Any, digests: Mapping[str, str]) -> list[str]:
    """Names under *root* that differ from, or are missing in, the wheel's RECORD."""
    expected: dict[str, str] = {}
    for item in distribution.files or []:
        path = Path(distribution.locate_file(item)).resolve()
        if path.is_relative_to(root) and item.hash is not None:
            expected[path.relative_to(root).as_posix()] = item.hash.value
    actual = {name: _urlsafe(value) for name, value in digests.items()}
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
        digests = hash_files(root)
        first = _FIRST_SEEN.setdefault(root, digests)
        entry.update(files=len(digests), sha256=_combined(first), install=_install_kind(distribution))
        if entry["install"] == "wheel":
            entry["record_mismatch"] = _record_mismatch(root, distribution, digests)
        else:
            entry["git"] = git_state(root)
    except Exception as exc:
        entry["error"] = type(exc).__name__
    return entry


def changed_files(root: Path) -> list[str]:
    """Files that no longer match what this process first saw."""
    root = root.resolve()
    first, now = _FIRST_SEEN.get(root, {}), hash_files(root)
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

    def __init__(self, plugin: Any, distribution: Any, cases: Sequence[Mapping[str, Any]]) -> None:
        import testpilot
        from testpilot.api import API_VERSION

        self._roots = {"core": Path(testpilot.__file__).parent}
        plugin_root = getattr(plugin, "plugin_root", None)
        if plugin_root is not None:
            self._roots["plugin"] = Path(plugin_root)
        installed = {"core": (core_distribution(), "unknown"), "plugin": (distribution, getattr(plugin, "version", ""))}
        self.packages = {name: describe_package(root, *installed[name]) for name, root in self._roots.items()}
        self.sdk = API_VERSION
        self.cases = case_digests(cases)

    def finish(self) -> dict[str, Any]:
        for name, root in self._roots.items():
            try:
                self.packages[name]["changed_during_run"] = changed_files(root)
            except OSError as exc:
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
    if path is None or text is None:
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
    return data
