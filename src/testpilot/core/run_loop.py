"""Run one round: bind, select, execute, keep evidence, write the report."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
import logging
from pathlib import Path
from typing import Any

from testpilot.core.case_utils import sanitize_case_id
from testpilot.core.execution_engine import UNKNOWN_REASON, RetryResult
from testpilot.core.prepared_run import PreparedRun
from testpilot.core.provenance import Provenance, case_digests, testbed_record
from testpilot.core.results import CaseSelectionError, OutcomeUnknown, PluginContractError, round_class
from testpilot.core.run_context import (
    CaseRunRecord,
    RunAborted,
    RunContext,
    RunResult,
    now_iso,
    write_json,
)
from testpilot.reporting.result_table import write_report

log = logging.getLogger(__name__)

__all__ = ["CaseRunRecord", "RunResult", "run"]


def _new_run_directory(orchestrator: Any, plugin_name: str) -> tuple[str, Path]:
    reports = Path(orchestrator.plugins_dir) / plugin_name / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    while True:
        run_id = datetime.now().strftime("%Y%m%dT%H%M%S%f")
        try:
            (reports / run_id).mkdir()
        except FileExistsError:
            continue
        return run_id, reports / run_id


def _optional(plugin: Any, name: str, *args: Any) -> Any:
    """Call a plugin hook that older or hand-made plugins may not have."""
    hook = getattr(plugin, name, None)
    return hook(*args) if hook is not None else None


def bind(plugin: Any, orchestrator: Any) -> bool:
    """Hand the testbed configuration and project root to the plugin; False when it refuses."""
    try:
        _optional(plugin, "bind_testbed_config", getattr(orchestrator, "config", None))
    except Exception:
        # The text may quote the operator's configuration, so only the fact is kept.
        log.error("plugin %s refused the testbed configuration", getattr(plugin, "name", "?"))
        return False
    _optional(plugin, "bind_project_root", getattr(orchestrator, "root", None))
    return True


def _apply_plugin_policy(plugin: Any, policy: dict[str, Any]) -> dict[str, Any]:
    """Core runs one case at a time, whatever the plugin asks for."""
    wanted = plugin.execution_policy({})
    asked = {**policy, **(wanted if isinstance(wanted, dict) else {})}
    own = {"mode": "sequential", "max_concurrency": 1}
    for key, value in own.items():
        if asked.get(key, value) != value:
            log.warning("%s execution %s=%s is not supported", getattr(plugin, "name", "plugin"), key, asked[key])
    return {**policy, **own}


def _check_cases(plugin: Any, cases: list[dict[str, Any]]) -> None:
    seen: dict[str, str] = {}
    for case in cases:
        _optional(plugin, "validate_case", case)
        case_id = str(case.get("id") or "").strip()
        if not case_id:
            raise PluginContractError("a selected case has no id")
        name = sanitize_case_id(case_id)
        if name in (".", "..") or len(f"{name}.json.part") > 255:
            raise PluginContractError(f"case id {case_id!r} cannot be a file name")
        if name in seen:
            raise PluginContractError(f"case ids {seen[name]!r} and {case_id!r} give the same file name")
        seen[name] = case_id


def _trace(retry: RetryResult, policy: dict[str, Any]) -> dict[str, Any]:
    verdict = "Pass" if retry.verdict else "Fail"
    return {
        "execution": policy,
        "attempts": [
            {**attempt, "status": "Pass" if attempt.get("verdict") else "Fail"}
            for attempt in retry.attempts
        ],
        "final": {
            "status": verdict,
            "evaluation_verdict": verdict,
            "attempts_used": retry.attempts_used,
            "comment": retry.comment,
            "diagnostic_status": retry.diagnostic_status,
            "abort_run": retry.abort_run,
            "abort_reason": retry.abort_reason,
        },
        "diagnostic_status": retry.diagnostic_status,
        "remediation_history": retry.remediation_history or [],
        "failure_snapshot": retry.failure_snapshot,
        "tier2_audit": retry.tier2_audit or [],
        "agent_recovered": bool(retry.agent_recovered),
    }


def _why(exc: BaseException) -> str:
    """Core wrote these two texts itself; any other text may hold a path or a secret."""
    own = isinstance(exc, (CaseSelectionError, PluginContractError))
    return str(exc) if own else type(exc).__name__


def run(
    orchestrator: Any,
    plugin_name: str,
    case_ids: list[str] | None = None,
    provider_config: dict[str, Any] | None = None,
    *,
    loaded_plugin: Any = None,
    round_index: int = 1,
) -> dict[str, Any]:
    """Run one round and return its payload.

    A plugin-owned runner decides order and extra work, but only ``RunContext`` keeps
    results, so the outcome never depends on what the runner returns. Only a plugin handed
    in as *loaded_plugin* is asked for a runner.
    """
    plugin = orchestrator.loader.load(plugin_name) if loaded_plugin is None else loaded_plugin
    root, topology = getattr(orchestrator, "root", None), getattr(orchestrator, "config", None)
    run_id, directory = _new_run_directory(orchestrator, plugin_name)
    record: dict[str, Any] = {
        "run_id": run_id, "plugin_name": plugin_name, "round": round_index,
        "status": "running", "overall": "FAIL", "reason": "",
        "started_at": now_iso(), "finished_at": "",
        "requested_case_ids": case_ids, "selected_case_ids": [], "unfinished_case_ids": [],
    }
    write_json(directory / "run.json", record)

    runner = None
    context: RunContext | None = None
    provenance: Provenance | None = None
    prepared, policy = PreparedRun(cases=[], artifacts={}), {}
    status, reason, error = "ok", "", None
    try:
        distribution = getattr(orchestrator.loader, "distribution_of", lambda _name: None)(plugin_name)
        provenance = Provenance(plugin, distribution)
        record["testbed"] = testbed_record(topology, plugin, root)
        bound = bind(plugin, orchestrator)
        if bound and loaded_plugin is not None:
            runner = _optional(plugin, "create_runner")
            if runner is None:
                plugin.create_reporter()  # existing tests pin this early call and the second load below
                plugin = orchestrator.loader.load(plugin_name)
                if plugin is loaded_plugin:
                    _optional(plugin, "bind_project_root", root)
                else:
                    bound = bind(plugin, orchestrator)
        if not bound:
            raise RunAborted("testbed_config_binding_failed")
        given = plugin.prepare_run(case_ids)
        prepared = PreparedRun(cases=list(given.cases), artifacts=dict(given.artifacts))
        cases = list(prepared.cases)
        _check_cases(plugin, cases)
        provenance.cases = case_digests(cases)
        selector = orchestrator.runner_selector
        agent_config = selector.load_agent_config(plugin_name, plugin=plugin)
        policy = _apply_plugin_policy(plugin, selector.build_execution_policy(agent_config))

        def execute(case: dict[str, Any]) -> tuple[RetryResult, dict[str, Any]]:
            orchestrator._build_execution_engine(
                plugin_name=plugin_name, plugin=plugin, agent_config=agent_config, run_id=run_id,
                case_id=str(case["id"]), runner={}, provider_config=provider_config,
            )
            retry = orchestrator.execution_engine.execute_with_retry(
                plugin=plugin, case=case, runner={}, execution_policy=policy
            )
            return retry, _trace(retry, policy)

        context = RunContext(
            plugin_name=plugin_name, project_root=root, topology=topology, run_id=run_id,
            round_index=round_index, artifact_dir=directory, cases=cases, execute=execute,
        )
        record.update(
            selected_case_ids=context.unfinished_case_ids, execution=policy,
            provenance=provenance.to_dict(),
        )
        write_json(directory / "run.json", record)
        if runner is not None:
            runner.run(context)
        else:
            for case in cases:
                context.run_case(case)
        if context.unfinished_case_ids:
            reason = "the runner recorded no result for some selected cases"
        elif not cases:
            reason = "no case was selected"
    except RunAborted as exc:
        status, reason = "aborted", str(exc)
    except OutcomeUnknown as exc:
        status, reason = "aborted", UNKNOWN_REASON
        log.error("runner of %s stopped: %s", plugin_name, exc)
    except Exception as exc:
        status, reason, error = "error", _why(exc), exc
    except BaseException as exc:
        status, reason, error = "interrupted", type(exc).__name__, exc
        if isinstance(exc, SystemExit):
            exc.code = exc.code or 130  # a hook that ends with "success" must not end the caller's script so
    if context is not None and context.abort is not None and error is None:
        status, reason = "aborted", context.abort["reason"]

    records = context.records if context is not None else []
    rows = context._rows if context is not None else []
    passed = status == "ok" and not reason and all(row["result"] == "Pass" for row in rows)
    record.update(
        status=status, overall="PASS" if passed else "FAIL", reason=reason, finished_at=now_iso(),
        unfinished_case_ids=context.unfinished_case_ids if context is not None else [],
        round_counts={round_class(rows, passed): 1},
    )
    if provenance is not None:
        record["provenance"] = provenance.finish()
    result = RunResult(
        cases=records, run_id=run_id, run_date=date.today(), plugin_name=plugin_name,
        artifact_dir=directory, agent_trace_dir=directory / "agent_trace", execution_policy=policy,
        plugin_version=record.get("provenance", {}).get("plugin", {}).get("version", ""), round=round_index, status=status,
        cases_count=len(prepared.cases), artifacts=dict(prepared.artifacts),
    )
    payload: dict[str, Any] = {}
    if status == "aborted":
        abort = dict(context.abort) if context is not None and context.abort else {
            "case_id": "", "reason": reason, "reason_code": reason, "executed_case_count": len(rows),
            "requested_case_count": len(case_ids or []) if context is None else len(context.cases),
            "unexecuted_case_ids": list(case_ids or []) if context is None else context.unfinished_case_ids,
        }
        write_json(directory / "run-abort.json", abort)
        payload.update(run_abort=abort, run_abort_path=str(directory / "run-abort.json"))
        result.artifacts["run_abort"] = abort

    write_json(directory / "run.json", record)  # Ctrl-C while a report is written must not leave "running"
    payload.update(_write_reports(plugin, result, record, rows, plugin_reporter=error is None and bool(rows)))
    payload.update(
        {key: record[key] for key in ("run_id", "plugin_name", "round", "status", "overall", "reason", "unfinished_case_ids")},
        plugin=plugin_name, cases_count=len(prepared.cases), results=rows, artifact_dir=str(directory),
        provenance=record.get("provenance"),
        **({"report_error": record["report_error"]} if "report_error" in record else {}),
    )
    _attach_agent_accounts(orchestrator, result, payload, error)
    if error is not None:
        error.run_payload = payload
        raise error
    return payload


def _write_reports(
    plugin: Any, result: RunResult, record: dict[str, Any], rows: list[dict[str, Any]], *, plugin_reporter: bool
) -> dict[str, Any]:
    """Let the plugin's reporter write its files, or write the core report."""
    try:
        reporter = _optional(plugin, "create_reporter") if plugin_reporter else None
        if reporter is not None:
            built = reporter.build_reports(result)
            return dict(built) if isinstance(built, Mapping) else {"plugin_report": built}
    except Exception as exc:
        log.exception("plugin reporter failed")
        record["report_error"] = f"plugin reporter failed: {type(exc).__name__}"
    path, problem = write_report(
        result.artifact_dir, record, rows, template=getattr(plugin, "report_template", None),
        fields=getattr(plugin, "report_fields", None),
        note=f"Report note. {record['report_error']}" if "report_error" in record else "",
    )
    record["report"] = path.name
    if problem:
        record["report_error"] = problem
    write_json(result.artifact_dir / "run.json", record)
    return {"report_path": str(path)}


def _attach_agent_accounts(orchestrator: Any, result: RunResult, payload: dict[str, Any], error: Any) -> None:
    """Keep the usage files and payload keys that existing tools read."""
    from testpilot.core.assistance_metrics import compute_assistance_metrics
    from testpilot.reporting import usage_reporter

    class _Skipped:
        status = "skipped_aborted" if error is not None else "unavailable"

        def to_dict(self) -> dict[str, str]:
            return {"status": self.status}

    try:
        ledger = orchestrator.usage_ledger
        for item in result.cases:
            for attempt in item.retry.attempts:
                if attempt.get("agent"):  # its tokens are in agent_takeover/<case>.json
                    ledger.finish_invocation(ledger.start_invocation(
                        run_id=result.run_id, session_id="", case_id=item.case_id, purpose="agent_recovery",
                        model=attempt["agent"]["cli"],
                    ), status="completed")
        usage = ledger.freeze()
        report = usage_reporter.build_core_cost_report(
            run_result=result, planning_by_case={}, agent_state={}, usage=usage, analysis=_Skipped(),
            agent_recovery_support=getattr(orchestrator, "agent_recovery_support", {}),
            metrics=compute_assistance_metrics(result.cases),
        )
        cost = usage_reporter.write_core_cost_artifacts(
            artifact_dir=result.artifact_dir, report=report, usage=usage, analysis=_Skipped()
        )
    except Exception as exc:
        cost = usage_reporter.CoreCostArtifacts(
            status="failed", analysis_status=_Skipped.status, error_type=type(exc).__name__
        )
    payload["core_cost_report"] = cost.to_payload()
    if error is not None:
        error.core_cost_report = cost.to_payload()
    payload.setdefault(
        "agent_session_degraded", getattr(orchestrator, "agent_session_degraded", {"degraded": False, "reason": ""})
    )
    payload["tier2_remediation"] = {
        "agent_recovered_case_ids": [r.case_id for r in result.cases if r.retry.agent_recovered],
        "audit": [dict(item) for r in result.cases for item in (r.retry.tier2_audit or [])],
    }
