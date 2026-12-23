"""What the Markdown, JSON and HTML reporters count, and what the accounts of agent calls count."""
from __future__ import annotations

from datetime import date
import json
from types import SimpleNamespace

import pytest

from testpilot.api import generate_reports
from testpilot.core.orchestrator import Orchestrator
from testpilot.core.plugin_loader import PluginLoader
from testpilot.core.usage_ledger import UsageLedger
from tests.demo import case, make_plugin, run


def _reports(folder, rows, meta, *formats):
    return [path.read_text(encoding="utf-8") for path in generate_reports(rows, {"title": "r", **meta}, folder, formats)]


@pytest.mark.parametrize("meta", [{}, {"plugin_summary": {"policy_version": "x"}}], ids=["alone", "with a plugin summary"])
@pytest.mark.parametrize("own", [True, False], ids=["rows of core", "rows of a plugin"])
def test_the_counts_come_from_the_verdicts(tmp_path, own, meta):
    def step(runtime_case, *_):
        if runtime_case["id"] == "raises":
            raise RuntimeError("x")
        return {"success": True}

    plugin = make_plugin(
        tmp_path / "demo", [case("good"), case("bad"), case("raises")],
        execute_step=step, evaluate=lambda runtime_case, _results: runtime_case["id"] == "good",
    )
    rows = run(plugin, tmp_path)["results"]
    if not own:
        rows = [{"case_id": row["case_id"], "diagnostic_status": row["result_type"] or "Pass"} for row in rows]
    markdown, data, page = _reports(tmp_path, rows, meta, "md", "json", "html")
    summary = json.loads(data)["summary"]
    assert [summary[f"{name}_cases"] for name in ("total", "pass", "failed", "other")] == [3, 1, 2, 0]
    assert summary["pass_rate"] == pytest.approx(1 / 3)
    assert summary.items() >= meta.get("plugin_summary", {}).items()
    assert "| 1 | 2 | 0 | `33.33%` |" in markdown
    for label, value in (("Total Cases", 3), ("Pass Cases", 1), ("Failed Cases", 2), ("Other Cases", 0), ("Pass Rate", "33.33%")):
        assert f'<div class="label">{label}</div><div class="value">{value}</div>' in page
    assert "\n".join(f"<td class='num'>{count}</td>" for count in (3, 1, 2, 0)) in page


def test_the_tables_have_no_column_for_a_row_of_a_source_table(tmp_path):
    rows = [{"case_id": "a", "source_row": 5, "diagnostic_status": "Pass", "comment": "ok"}]
    markdown, page = _reports(tmp_path, rows, {}, "md", "html")
    assert "| case_id | diagnostic_status | comment |\n" in markdown and "| a | Pass | ok |\n" in markdown
    assert "<th>Case ID</th>\n<th>Overall</th><th>Diagnostic</th><th>Comment</th>" in page


def test_odd_values_of_a_plugin_do_not_break_the_report(tmp_path):
    cases = [{"case_id": "a", "case_duration_seconds": "n/a"}, {"case_id": "b"}]
    versions = {"parts": ["x", "y"], "by day": {"z": {date(2026, 1, 1): 1}}}
    markdown, page = _reports(tmp_path, cases, {"version_manifest": versions, "site": ""}, "md", "html")
    assert '- **parts**: `["x", "y"]`' in markdown and "datetime.date(2026, 1, 1)" in markdown
    assert "_Timing data unavailable._" in markdown and "Timing data unavailable." in page
    assert "Site:" not in page


def test_the_time_of_the_suite_is_that_of_its_cases_when_the_plugin_gives_none(tmp_path):
    times = (("a", "10:00", "10:01", 60), ("b", "10:01", "10:03", 121.4))
    cases = [dict(zip(("case_id", "case_started_at", "case_finished_at", "case_duration_seconds"), row)) for row in times]
    markdown, page = _reports(tmp_path, cases, {}, "md", "html")
    assert "| suite run | `10:00` | `10:03` | `00:03:01` |" in markdown
    assert "<td>suite run</td><td><code>10:00</code></td><td><code>10:03</code></td><td><code>00:03:01</code></td>" in page


def _usage(event_type="assistant.usage", **data):
    values = {"api_call_id": "call", "input_tokens": 3, "output_tokens": 2, **data}
    return SimpleNamespace(type=event_type, data=SimpleNamespace(**values))


def test_a_call_without_a_price_or_an_event_id_is_counted():
    ledger = UsageLedger()
    binding = ledger.start_invocation(run_id="r", session_id="s", case_id="A", purpose="agent_recovery", model="m")
    assert ledger.ingest_event(_usage(), binding=binding)
    assert not ledger.ingest_event(_usage("assistant.message", api_call_id="other"), binding=binding)
    assert not ledger.ingest_event(_usage(api_call_id="no tokens", input_tokens=None), binding=binding)
    snapshot = ledger.freeze()
    assert not ledger.ingest_event(_usage(api_call_id="late"), binding=binding)
    assert (snapshot.model_tokens(), snapshot.usage[0].provider_cost_units, snapshot.rejected_usage_events) == (5, None, 1)
    assert ledger.snapshot().usage == snapshot.usage


def test_a_failed_agent_call_is_the_last_one_of_its_run_and_not_of_the_next(tmp_path, monkeypatch):
    (tmp_path / "agent-config.yaml").write_text(
        "hooks: {enabled_hooks: [pre_case, on_failure, on_retry]}\n"
        "remediation: {enabled: true, tier2: {enabled: true, escalate_after_tier1_failures: 1}}\n"
    )
    ready, asked = [], []

    def agent(prompt, *, timeout_seconds):
        asked.append(timeout_seconds)
        raise TimeoutError

    def verify(runtime_case, _topology):
        runtime_case["_last_failure"] = {"category": "environment", "reason_code": "not_ready"}
        return bool(ready)

    plugin = make_plugin(
        tmp_path, verify_env=verify,
        build_tier2_remediation_context=lambda *_, **__: {
            "verify_env_definition": "the box answers",
            "capabilities": [{"executor_key": "repair", "execution_boundary": "the bench"}],
        },
        execute_tier2_remediation=lambda *_: {"success": False},
    )
    monkeypatch.setitem(PluginLoader._overrides, "demo", plugin)
    orchestrator = Orchestrator(project_root=tmp_path)
    orchestrator.agent_adapter = agent
    failed = orchestrator.run("demo")
    assert (len(failed["results"]), asked) == (2, [60.0])
    assert failed["agent_session_degraded"] == {"degraded": True, "reason": "TimeoutError"}
    ready.append(True)
    passed = orchestrator.run("demo", ["B"])
    assert (passed["overall"], passed["agent_session_degraded"]) == ("PASS", {"degraded": False, "reason": ""})
    assert list(orchestrator.agent_recovery_support) == ["B"]
    ready.clear()
    orchestrator.run("demo", ["B"])
    assert len(asked) == 2
