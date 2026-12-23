"""Case utility functions — pure helpers for case filtering and ID handling."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import re
from typing import Any


def safe_int(value: Any, default: int) -> int:
    """Convert *value* to int, falling back to *default*."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def safe_float(value: Any, default: float) -> float:
    """Convert *value* to float, falling back to *default*."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def detached(value: Any) -> Any:
    """Copy *value*. What cannot be copied, such as a process or a lock, becomes its type name."""
    try:
        return deepcopy(value)
    except Exception:
        if isinstance(value, Mapping):
            return {key: detached(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [detached(item) for item in value]
        return f"<{type(value).__name__}>"


def sanitize_case_id(case_id: str) -> str:
    """Return a filesystem-safe variant of *case_id*."""
    normalized = re.sub(r"[^A-Za-z0-9._-]+", "_", case_id.strip())
    return normalized or "case"


def normalize_step_command(value: Any) -> str | list[str]:
    """Normalize a step command while preserving `str | list[str]` semantics."""
    if isinstance(value, list):
        commands: list[str] = []
        for item in value:
            text = str(item).strip()
            if text:
                commands.append(text)
        return commands
    return str(value or "").strip()


def step_command_lines(value: Any) -> list[str]:
    """Return the step command as a list of executable command strings."""
    normalized = normalize_step_command(value)
    if isinstance(normalized, list):
        return normalized
    return [normalized] if normalized else []


def stringify_step_command(value: Any) -> str:
    """Return a display string for `str | list[str]` step commands."""
    normalized = normalize_step_command(value)
    if isinstance(normalized, list):
        return "\n".join(normalized).strip()
    return normalized


def case_aliases(case: dict[str, Any]) -> list[str]:
    """Extract the list of alias strings from *case*."""
    raw_aliases = case.get("aliases")
    if not isinstance(raw_aliases, list):
        return []
    aliases: list[str] = []
    for item in raw_aliases:
        alias = str(item).strip()
        if alias:
            aliases.append(alias)
    return aliases


def case_matches_requested_ids(
    case: dict[str, Any],
    requested_ids: set[str],
) -> bool:
    """Return True if *case* id or any alias is in *requested_ids*."""
    case_ids = {str(case.get("id", "")).strip(), *case_aliases(case)}
    return bool((case_ids - {""}) & requested_ids)
