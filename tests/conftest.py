from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def no_agent_of_the_developer(tmp_path_factory, monkeypatch):
    """An agents.yaml in the developer's home must never start an agent in a test."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.getbasetemp() / "empty-config"))
