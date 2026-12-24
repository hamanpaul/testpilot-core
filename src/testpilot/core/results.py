"""What a plugin hook may return, and the result type core gives a failure."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

RESULT_TYPES = ("FailTest", "FailEnv", "FailConfig", "Inconclusive")
CONTRACT_REASON = "plugin_contract_invalid"

_CATEGORY_TYPE = {
    "environment": "FailEnv",
    "session": "FailEnv",
    "configuration": "FailConfig",
    "config": "FailConfig",
    "test": "FailTest",
    "semantic": "FailTest",
}
# "" and "inconclusive" mean "no category given"; any other unknown word is Inconclusive.
_TYPE_CATEGORY = {
    "FailTest": "test", "FailEnv": "environment", "FailConfig": "configuration", "Inconclusive": "unclear",
}
# A hook that returns False without giving a category gets the type of its phase.
_PHASE_TYPE = {
    "setup_env": "FailEnv",
    "verify_env": "FailEnv",
    "execute_step": "FailTest",
    "evaluate": "FailTest",
}
# These two are core's own finding, so a category the plugin gave earlier does not count.
_FINAL_PHASE_TYPE = {"contract": "FailConfig", "unknown": "FailEnv"}
_STEP_OUTCOMES = {"completed": False, "unknown": True, "accepted": True, "ambiguous": True}


class PluginContractError(Exception):
    """A plugin broke its contract. Never a Pass, never retried."""


class CaseSelectionError(LookupError):
    """A requested case does not exist."""


class OutcomeUnknown(RuntimeError):
    """Raise from any hook when it cannot be told whether a command took effect.

    Core records FailEnv, does not retry, does not call teardown, and stops the run.
    """

    def __init__(self, comment: str = "") -> None:
        super().__init__(comment)
        self.transport_result = {"outcome": "unknown"}


def strict_bool(what: str, value: Any) -> bool:
    if type(value) is not bool:
        raise PluginContractError(f"{what} must return True or False, got {type(value).__name__}")
    return value


def declared_evidence(result: Any) -> dict[str, Any] | None:
    """Return only what the plugin explicitly reported to core about certainty.

    Two places count: the core-owned key ``outcome`` and a receipt handed over under
    ``transport_result``. Every other key belongs to the plugin and is never read.
    """
    if not isinstance(result, Mapping):
        return None
    declared: dict[str, Any] = {}
    outcome = result.get("outcome")
    if isinstance(outcome, str) and _STEP_OUTCOMES.get(outcome.strip().lower()):
        declared["outcome"] = outcome.strip()
    if isinstance(result.get("transport_result"), Mapping):
        declared["transport_result"] = result["transport_result"]
    return declared


def check_step_result(result: Any) -> Mapping[str, Any]:
    """Validate a step result whose outcome is already known to be certain."""
    if not isinstance(result, Mapping):
        raise PluginContractError(f"execute_step must return a mapping, got {type(result).__name__}")
    if "success" not in result:
        raise PluginContractError("execute_step result has no 'success' key")
    success, outcome = result["success"], result.get("outcome", "completed")
    if type(success) is not bool:
        raise PluginContractError(
            f"execute_step result 'success' must be True or False, got {type(success).__name__}"
        )
    if type(outcome) is not str or outcome.strip().lower() not in _STEP_OUTCOMES:
        raise PluginContractError(
            f"execute_step result 'outcome' must be 'completed' or 'unknown', got {outcome!r}"
        )
    return result


def step_list(case: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the steps of *case*, each a mapping with its own id."""
    raw = case.get("steps", [])
    if not isinstance(raw, list):
        raise PluginContractError(f"case 'steps' must be a list, got {type(raw).__name__}")
    steps: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, Mapping):
            raise PluginContractError(f"case step must be a mapping, got {type(item).__name__}")
        step = dict(item)
        step_id = str(step.get("id", "step"))
        if step_id in seen:
            raise PluginContractError(f"case has two steps with id {step_id!r}")
        seen.add(step_id)
        steps.append(step)
    return steps


def fail(
    case: dict[str, Any], result_type: str, comment: str, *,
    reason_code: str = "", abort_run: bool = False, skip_teardown: bool = False,
) -> bool:
    """Say why this attempt fails, and return False so a hook can ``return fail(...)``."""
    if result_type not in _TYPE_CATEGORY:
        raise PluginContractError(
            f"fail result_type must be one of {', '.join(RESULT_TYPES)}, got {result_type!r}"
        )
    if skip_teardown and not abort_run:
        raise PluginContractError("fail skip_teardown needs abort_run=True: no case may start on a bench left as it is")
    case["_last_failure"] = {
        "case_id": case.get("id", ""),
        "attempt_index": case.get("_attempt_index", 1),
        "category": _TYPE_CATEGORY[result_type],
        "comment": comment,
        "reason_code": reason_code,
        "abort_run": abort_run,
        "skip_teardown": skip_teardown,
    }
    return False


def round_class(rows: list[dict[str, Any]], passed: bool) -> str:
    """Count a round once: a test failure is never hidden by an environment one."""
    kinds = {row["result_type"] for row in rows if row["result"] != "Pass"}
    for kind in RESULT_TYPES:
        if kind in kinds:
            return kind
    return "Pass" if passed else "Incomplete"


def classify(
    *,
    verdict: bool,
    remediated: bool,
    failure_snapshot: Mapping[str, Any] | None,
    failed_phase: str,
) -> str:
    if verdict:
        return "PassAfterRemediation" if remediated else "Pass"
    if failed_phase in _FINAL_PHASE_TYPE:
        return _FINAL_PHASE_TYPE[failed_phase]
    category = str((failure_snapshot or {}).get("category", "") or "").strip().lower()
    if category and category != "inconclusive":
        return _CATEGORY_TYPE.get(category, "Inconclusive")
    return _PHASE_TYPE.get(failed_phase, "Inconclusive")
