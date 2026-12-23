"""core_check states which core it checks; both statements follow a new version."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import testpilot
from testpilot.api import API_VERSION

ROOT = Path(testpilot.__file__).resolve().parents[2]
CORE_CHECK = ROOT / "examples" / "sample_echo" / "core_check"


def test_core_check_requires_exactly_this_version() -> None:
    project = tomllib.loads((CORE_CHECK / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert project["dependencies"] == [f"testpilot-core=={version}"]


def test_core_check_asks_for_exactly_this_sdk() -> None:
    plugin = (CORE_CHECK / "testpilot_core_check" / "plugin.py").read_text(encoding="utf-8")
    assert re.findall(r'^    api_version = "(.+?)"', plugin, re.MULTILINE) == [API_VERSION]
