"""The one object through which a round executes cases and keeps their results."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
import json
import os
from pathlib import Path
import time
from typing import Any

from testpilot.core.case_utils import sanitize_case_id
from testpilot.core.execution_engine import RetryResult
from testpilot.core.provenance import case_digests
from testpilot.core.results import RESULT_TYPES, PluginContractError, strict_bool

RESULTS_FILE = "results.jsonl"


@dataclass
class CaseRunRecord:
    """Execution record for one case in one round."""

    case: dict[str, Any]
    retry: RetryResult
    trace_path: str
    started_at: str
    finished_at: str
    duration_seconds: float
    case_id: str = ""
    round: int = 1
    source: str = "core"

    def row(self) -> dict[str, Any]:
        """The facts every report uses. The verdict is copied, never derived."""
        kind = self.retry.diagnostic_status
        agent = next((a["agent"]["end_reason"] for a in self.retry.attempts if a.get("agent")), "")
        return {
            "case_id": self.case_id,
            "round": self.round,
            "result": "Pass" if self.retry.verdict else "Fail",
            "result_type": "" if kind == "Pass" else kind,
            "duration_seconds": self.duration_seconds,
            "attempts_used": self.retry.attempts_used,
            "comment": self.retry.comment,
            "source": self.source,
            "agent": agent,
        }


@dataclass
class RunResult:
    """What a plugin reporter receives after a round."""

    cases: list[CaseRunRecord]
    run_id: str
    run_date: date
    plugin_name: str
    artifact_dir: Path
    agent_trace_dir: Path
    execution_policy: dict[str, Any]
    plugin_version: str = ""
    round: int = 1
    status: str = "ok"
    cases_count: int = 0
    artifacts: dict[str, Any] = field(default_factory=dict)


class RunAborted(Exception):
    """Ends the round. Raised again by every later call, so it cannot be swallowed."""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _as_json(value: Any) -> str:
    return os.fspath(value) if isinstance(value, os.PathLike) else f"<{type(value).__name__}>"


def write_json(path: Path, payload: Any) -> None:
    """Replace *path* in one step. A value JSON cannot hold is stored as its type name."""
    options = {"ensure_ascii": False, "indent": 2, "default": _as_json, "skipkeys": True}
    try:
        text = json.dumps(payload, **options)
    except ValueError:  # a value that contains itself
        text = json.dumps({key: repr(value) for key, value in payload.items()}, **options)
    part = path.with_name(path.name + ".part")
    part.write_text(text + "\n", encoding="utf-8", errors="backslashreplace")
    part.replace(path)


class RunContext:
    """Handed to the core loop and to a plugin-owned runner alike."""

    def __init__(
        self,
        *,
        plugin_name: str,
        project_root: Path | None,
        topology: Any,
        run_id: str,
        round_index: int,
        artifact_dir: Path,
        cases: list[dict[str, Any]],
        execute: Callable[[dict[str, Any]], tuple[RetryResult, dict[str, Any]]],
    ) -> None:
        self.plugin_name = plugin_name
        self.project_root = project_root
        self.topology = topology
        self.run_id = run_id
        self.round = round_index
        self.artifact_dir = artifact_dir
        self.cases = cases
        self.records: list[CaseRunRecord] = []
        self._rows: list[dict[str, Any]] = []
        self.abort: dict[str, Any] | None = None
        self._execute = execute
        self._selected = {str(case.get("id", "?")): case for case in cases}
        self._digests = case_digests(cases)

    def run_case(self, case: dict[str, Any]) -> CaseRunRecord:
        """Execute one selected case under the core contract and record its result."""
        case_id = self._admit(str(case.get("id", "?")))
        selected = self._selected[case_id]
        # run.json holds the digest of the selected case, so a change in place is refused as well.
        if case != selected or case_digests([selected]) != {case_id: self._digests[case_id]}:
            raise PluginContractError(f"case {case_id!r} is not the selected one; run_case takes it unchanged")
        folder = self.artifact_dir / "artifacts" / sanitize_case_id(case_id)
        folder.mkdir(parents=True, exist_ok=True)
        started, clock = now_iso(), time.monotonic()
        try:
            retry, trace = self._execute({**case, "_artifact_dir": str(folder)})
        finally:
            for empty in (folder, folder.parent):
                if empty.is_dir() and not any(empty.iterdir()):
                    empty.rmdir()
        return self._keep(case, case_id, retry, trace, started, time.monotonic() - clock, "core")

    def record(
        self,
        case_id: str,
        *,
        passed: bool,
        result_type: str = "",
        duration_seconds: float = 0.0,
        comment: str = "",
    ) -> CaseRunRecord:
        """Record a selected case the plugin executed itself. The report says so."""
        case_id = self._admit(str(case_id))
        strict_bool("record passed", passed)
        if passed and result_type:
            raise PluginContractError("record takes a result_type only for a failure")
        if not passed and (result_type or "FailTest") not in RESULT_TYPES:
            raise PluginContractError(
                f"record result_type must be one of {', '.join(RESULT_TYPES)}, got {result_type!r}"
            )
        duration_seconds, comment = float(duration_seconds), str(comment or "")
        kind = "Pass" if passed else result_type or "FailTest"
        attempt = {"attempt": 1, "verdict": passed, "comment": comment}
        retry = RetryResult(
            verdict=passed, comment=comment, commands=[], outputs=[], attempts=[attempt],
            attempts_used=1, max_attempts=1, diagnostic_status=kind,
        )
        trace = {"attempts": [attempt], "final": {"status": "Pass" if passed else "Fail", "comment": comment}}
        return self._keep(
            self._selected[case_id], case_id, retry, trace, now_iso(), duration_seconds, "plugin_runner"
        )

    @property
    def unfinished_case_ids(self) -> list[str]:
        done = {record.case_id for record in self.records}
        return [case_id for case_id in self._selected if case_id not in done]

    def stop(self, reason: str, case_id: str = "") -> None:
        """Abort the round: nothing more may run."""
        self.abort = {
            "case_id": case_id,
            "reason": reason,
            "executed_case_count": len(self.records),
            "requested_case_count": len(self.cases),
            "unexecuted_case_ids": self.unfinished_case_ids,
        }
        write_json(self.artifact_dir / "run-abort.json", self.abort)
        raise RunAborted(reason)

    def _admit(self, case_id: str) -> str:
        if self.abort is not None:
            raise RunAborted(self.abort["reason"])
        if case_id not in self._selected:
            raise PluginContractError(f"case {case_id!r} is not selected in this run")
        if case_id not in self.unfinished_case_ids:
            raise PluginContractError(f"case {case_id!r} already has a result in this round")
        return case_id

    def _keep(
        self, case: dict[str, Any], case_id: str, retry: RetryResult, trace: Mapping[str, Any],
        started: str, seconds: float, source: str,
    ) -> CaseRunRecord:
        path = self.artifact_dir / "agent_trace" / f"{sanitize_case_id(case_id)}.json"
        record = CaseRunRecord(
            case=case, retry=retry, trace_path=str(path), started_at=started, finished_at=now_iso(),
            duration_seconds=round(seconds, 3), case_id=case_id, round=self.round, source=source,
        )
        row = record.row()
        try:
            path.parent.mkdir(exist_ok=True)
            write_json(path, {"run_id": self.run_id, "plugin": self.plugin_name, "case_id": case_id, **trace})
            with (self.artifact_dir / RESULTS_FILE).open("a", encoding="utf-8", errors="backslashreplace") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            self.records.append(record)
            self._rows.append(row)
        finally:
            if retry.abort_run:
                self.stop(retry.abort_reason, case_id)
        return record
