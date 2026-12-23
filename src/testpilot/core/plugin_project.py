"""Load a plugin straight from an on-disk project directory (path mode, #30).

Registry mode resolves a plugin through the installed ``testpilot.plugins``
entry points. Path mode instead points at a plugin **project root** — the
directory holding ``pyproject.toml`` — and loads the plugin it declares,
without requiring that project to be installed into the current environment.

The project's own ``[project.entry-points."testpilot.plugins"]`` table is the
single source of truth for the plugin's name and import target, so path mode
and registry mode agree on identity; only the resolution route differs.
"""

from __future__ import annotations

import importlib
import logging
from pathlib import Path
import sys
import tomllib
from typing import Any

from testpilot.core.plugin_base import PluginBase
from testpilot.core.plugin_loader import OLDER_SDK_HINT, _check_api_compat, incompatible_import

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "testpilot.plugins"
PYPROJECT_NAME = "pyproject.toml"


class PluginProjectError(Exception):
    """Raised when a path does not resolve to a loadable plugin project."""


def resolve_project_root(path: str | Path) -> Path:
    """Normalize *path* to an existing plugin-project directory."""
    candidate = Path(path).expanduser().resolve()
    if not candidate.exists():
        raise PluginProjectError(f"plugin project path not found: {path}")
    if not candidate.is_dir():
        raise PluginProjectError(
            f"plugin project path is not a directory: {candidate}"
        )
    return candidate


def read_project_entry_points(project_root: Path) -> dict[str, str]:
    """Return the project's declared ``testpilot.plugins`` entry points."""
    pyproject = project_root / PYPROJECT_NAME
    if not pyproject.is_file():
        raise PluginProjectError(
            f"{project_root} is not a plugin project: no {PYPROJECT_NAME}"
        )
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise PluginProjectError(f"cannot parse {pyproject}: {exc}") from exc

    declared = (
        data.get("project", {}).get("entry-points", {}).get(ENTRY_POINT_GROUP, {})
    )
    entry_points: dict[str, str] = {}
    for raw_name, raw_value in declared.items() if isinstance(declared, dict) else []:
        # Normalize once, then filter on the normalized form: filtering the raw
        # key while storing the stripped one let a padded key like " _hidden"
        # slip past the reserved-name check and land as "_hidden".
        name = raw_name.strip()
        value = str(raw_value).strip()
        if not name or not value or name.startswith("_"):
            continue
        entry_points[name] = value
    if not entry_points:
        raise PluginProjectError(
            f"{project_root} declares no {ENTRY_POINT_GROUP} entry point in "
            f"{PYPROJECT_NAME}; it is not a TestPilot plugin project"
        )
    return entry_points


def _import_from_project(name: str, module_name: str, project_root: Path) -> Any:
    """Import *module_name* so that the copy under *project_root* wins.

    Prepending the project to ``sys.path`` is not sufficient on its own: if the
    same distribution is also pip-installed, its top-level package is already in
    ``sys.modules`` and ``import_module`` would hand back that cached copy —
    path mode would silently exercise the installed tree instead of the one the
    operator pointed at. So the stale top-level package (and its submodules) is
    evicted first, and the result is verified to actually live under the
    project root before it is used. The same goes for every other module of the
    project, such as a second package with its verdict rules.
    """
    root_text = str(project_root)
    sys.path[:] = [root_text, *(entry for entry in sys.path if entry != root_text)]

    own = {entry.stem for entry in project_root.iterdir() if entry.is_dir() or entry.suffix == ".py"}
    own -= {"__main__", "testpilot", *sys.stdlib_module_names}  # a folder json/ must not replace the json in use
    for top_level in own | {module_name.split(".")[0]}:
        cached = sys.modules.get(top_level)
        if cached is not None and not _module_is_under(cached, project_root):
            for stale in [key for key in sys.modules if key == top_level or key.startswith(f"{top_level}.")]:
                del sys.modules[stale]
    importlib.invalidate_caches()

    from testpilot.api import API_VERSION

    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise incompatible_import(name, exc, API_VERSION) or PluginProjectError(
            f"cannot import {module_name!r} from {project_root}: {exc}; {OLDER_SDK_HINT}"
        ) from exc

    if not _module_is_under(module, project_root):
        located = getattr(module, "__file__", None) or "<unknown location>"
        raise PluginProjectError(
            f"refusing to run: {module_name!r} resolved to {located}, which is "
            f"outside the requested project {project_root}"
        )
    return module


def _module_is_under(module: Any, project_root: Path) -> bool:
    module_file = getattr(module, "__file__", None)
    # A namespace package has no file, only search paths; an installed copy may be one of them.
    places = [module_file] if module_file else getattr(module, "__path__", [])
    return all(Path(place).resolve().is_relative_to(project_root) for place in places)


def load_plugin_project(path: str | Path) -> tuple[str, PluginBase]:
    """Load the single plugin declared by the project at *path*.

    Returns ``(plugin_name, instance)``. Raises :class:`PluginProjectError`
    when the path is not a plugin project, when the project declares more than
    one plugin (ambiguous — refuse rather than guess), or when the declared
    entry point does not resolve to a usable :class:`PluginBase` subclass.
    """
    project_root = resolve_project_root(path)
    entry_points = read_project_entry_points(project_root)
    if len(entry_points) > 1:
        names = ", ".join(sorted(entry_points))
        raise PluginProjectError(
            f"{project_root} declares multiple {ENTRY_POINT_GROUP} entry points "
            f"({names}); path mode needs exactly one — install the project and "
            f"select by name instead"
        )

    name, target = next(iter(entry_points.items()))
    module_name, separator, attribute = target.partition(":")
    module_name = module_name.strip()
    attribute = attribute.strip()
    if not separator or not module_name or not attribute:
        raise PluginProjectError(
            f"invalid {ENTRY_POINT_GROUP} entry point for {name!r}: {target!r} "
            f"(expected 'module:Attribute')"
        )

    from testpilot.api import API_VERSION

    module = _import_from_project(name, module_name, project_root)
    plugin_cls = getattr(module, attribute, None)
    if plugin_cls is None:
        raise PluginProjectError(
            f"{module_name!r} does not define {attribute!r} (declared by {name!r})"
        )
    if not isinstance(plugin_cls, type) or not issubclass(plugin_cls, PluginBase):
        raise PluginProjectError(
            f"plugin class must inherit PluginBase: {plugin_cls!r}"
        )

    # Same SDK-compat contract as registry mode — path mode must not become a
    # way to sidestep the API version gate.
    _check_api_compat(name, getattr(plugin_cls, "api_version", None), API_VERSION)

    try:
        instance = plugin_cls()
    except Exception as exc:
        raise PluginProjectError(
            f"cannot instantiate plugin {name!r} from {project_root}: {exc}"
        ) from exc

    log.debug("loaded plugin from project path: %s v%s (%s)", instance.name, instance.version, project_root)
    return name, instance
