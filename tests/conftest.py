from __future__ import annotations

import os
import subprocess

import pytest


@pytest.fixture(autouse=True)
def no_agent_of_the_developer(tmp_path_factory, monkeypatch):
    """An agents.yaml in the developer's home must never start an agent in a test."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.getbasetemp() / "empty-config"))


@pytest.fixture(scope="session")
def bwrap():
    """The real sandbox. A developer's machine without it skips; CI prepares it, so there it must work."""
    try:
        subprocess.run(
            ["bwrap", "--unshare-all", "--unshare-user", "--disable-userns", "--ro-bind", "/", "/", "true"],
            check=True, capture_output=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        (pytest.fail if os.environ.get("CI") else pytest.skip)(f"no sandbox: {exc}")
