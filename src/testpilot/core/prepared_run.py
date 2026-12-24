"""Typed payload returned by ``PluginBase.prepare_run()``."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class PreparedRun:
    """Selected cases, plus values the plugin's own reporter wants back.

    Core no longer talks to a device before a run, so ``no_io`` has no effect.
    It stays so that existing calls keep working.
    """

    cases: list[dict[str, Any]]
    artifacts: dict[str, Any] = field(default_factory=dict)
    no_io: bool = False
