"""Run the same selection for several rounds and keep one summary."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
import json
from pathlib import Path
import re
import time
from typing import Any

from testpilot.core.results import round_class
from testpilot.core.run_context import RESULTS_FILE, now_iso, write_json
from testpilot.reporting.result_table import write_report

_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_ENDED = ("requested rounds done", "duration reached")


def parse_duration(text: str) -> int:
    """Seconds from ``90s``, ``45m``, ``12h``, ``2d`` or a combination such as ``1h30m``."""
    parts = re.findall(r"(\d+)([smhd])", text)
    seconds = sum(int(number) * _UNITS[unit] for number, unit in parts)
    if "".join(number + unit for number, unit in parts) != text or seconds < 1:
        raise ValueError(f"invalid duration {text!r}; use for example 90s, 45m, 12h, 1h30m")
    return seconds


def run_rounds(
    run_round: Callable[[int], dict[str, Any]],
    *,
    plugin: Any,
    plugin_name: str,
    repeat: int | None = None,
    duration: float | None = None,
    stop_on_fail: bool = False,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Start rounds until the count, the time limit or a stop condition is reached."""
    if repeat is not None and (type(repeat) is not int or repeat < 1):
        raise ValueError("repeat must be a whole number of at least 1")
    if duration is not None and not duration > 0:
        raise ValueError("duration must be more than zero")
    begin, counts, rows = clock(), Counter(), []
    summary: dict[str, Any] = {
        "plugin_name": plugin_name, "run_id": "", "status": "running", "overall": "FAIL", "reason": "",
        "started_at": now_iso(), "finished_at": "", "round_counts": counts, "unfinished_case_ids": [],
        "same_source": True,
    }
    directory: Path | None = None
    error: BaseException | None = None
    index, stop, cases = 0, "", None
    while not stop:
        index += 1
        try:
            payload = run_round(index)
        except BaseException as exc:
            ended = "error" if isinstance(exc, Exception) else "interrupted"
            error, payload = exc, getattr(exc, "run_payload", {"status": ended, "overall": "FAIL"})
        status = payload["status"]
        done = [{**row, "run_id": payload["run_id"]} for row in payload.get("results", [])]
        kind = round_class(done, payload["overall"] == "PASS")
        counts[kind] += 1
        rows += done
        if error is not None or status == "aborted":
            stop = f"round {index} {status}: {payload.get('reason') or type(error).__name__}"
        elif stop_on_fail and kind == "FailTest":
            stop = f"round {index} had a FailTest"
        elif repeat is not None and index >= repeat:
            stop = _ENDED[0]
        elif duration is not None and clock() - begin >= duration:
            stop = _ENDED[1]
        if directory is None and "artifact_dir" in payload:
            first = Path(payload["artifact_dir"])
            directory = first.with_name(f"repeat-{first.name}")
            directory.mkdir()
            summary["run_id"] = directory.name
        names = [*summary["unfinished_case_ids"], *payload.get("unfinished_case_ids", [])]
        summary["unfinished_case_ids"] = list(dict.fromkeys(names))
        source = payload.get("provenance") or {}
        cases = source.get("cases") if index == 1 else cases
        # A recorded hash is always that of the code this process loaded; only these lists show an edit.
        edited = [source.get(name, {}).get("changed_during_run") for name in ("core", "plugin")]
        summary["same_source"] &= edited == [[], []] and source["cases"] == cases != {}
        if stop:
            summary.update(
                finished_at=now_iso(), reason=stop,
                status=status,
                overall="PASS" if stop in _ENDED and set(counts) == {"Pass"} else "FAIL",
            )
        if directory is not None:
            with (directory / RESULTS_FILE).open("a", encoding="utf-8", errors="backslashreplace") as stream:
                stream.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in done)
            write_json(directory / "summary.json", summary)
    result = {**summary, "round_counts": dict(counts), "results": rows, "artifact_dir": str(directory or "")}
    if directory is not None:
        path, problem = write_report(
            directory, summary, rows, template=getattr(plugin, "report_template", None),
            fields=getattr(plugin, "report_fields", None),
        )
        result.update(report_path=str(path), **({"report_error": problem} if problem else {}))
    if error is not None:
        error.run_payload = result
        raise error
    return result
