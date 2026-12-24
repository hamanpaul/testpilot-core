"""The gate that keeps an installation of core at a tenth of its old size."""
from __future__ import annotations

import runpy
from pathlib import Path

import pytest

GATE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "check_installed_size.py"))


@pytest.mark.parametrize("names, size, code", [
    (("testpilot-core", "click", "PyYAML"), 100, 0),
    (("testpilot-core", "click", "PyYAML", "rich"), 100, 1),
    (("testpilot-core", "click"), 100, 1),
    (("testpilot-core", "click", "PyYAML"), GATE["LIMIT"] + 1, 1),
])
def test_size_and_contents_are_checked(tmp_path, names, size, code):
    for name in names:
        info = tmp_path / f"{name}-1.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1\n")
    with (tmp_path / "data").open("wb") as stream:
        stream.truncate(size)  # a sparse file: it only looks large
    assert GATE["main"](str(tmp_path)) == code
