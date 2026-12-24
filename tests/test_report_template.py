"""How a text report is filled: the built-in Markdown table and a plugin's own template."""

from __future__ import annotations

import pytest

from testpilot.reporting.result_table import DEFAULT_TEMPLATE, TemplateError, fill, write_report

RUN = {
    "plugin_name": "demo", "run_id": "r1", "started_at": "10:00", "finished_at": "10:05", "status": "ok",
    "overall": "FAIL", "reason": "", "round_counts": {"FailTest": 1, "Pass": 2}, "unfinished_case_ids": ["C", "D"],
}


def row(case_id="A", **changes):
    return {
        "case_id": case_id, "round": 1, "result": "Fail", "result_type": "FailTest", "duration_seconds": 12.345,
        "comment": "limit", "agent": "", **changes,
    }


PASSED = row("B", result="Pass", result_type="", duration_seconds=0, comment="")


def test_the_built_in_report():
    rows = [row(comment="limit | file\n is missing \\ <b>", agent="done"), PASSED, row("E", agent="refused")]
    assert fill(DEFAULT_TEMPLATE, RUN, rows) == """\
# demo

- Overall: FAIL
- Status: ok
- Reason: —
- Rounds: 3 (1 FailTest, 2 Pass)
- Not run: C, D
- Agent took over: A (done)
- Run: r1
- Started: 10:00
- Finished: 10:05

| Case ID | Duration | Round | Result | Result type |
|---|---|---|---|---|
| A | 12.3 s | 1 | Fail | FailTest |
| B | 0.0 s | 1 | Pass | — |
| E | 12.3 s | 1 | Fail | FailTest |

## Failures

- A (round 1, FailTest): limit \\| file<br>is missing \\\\ &lt;b&gt;
- E (round 1, FailTest): limit
"""


def test_an_html_report_escapes_every_value():
    text = "{{status}}\n{{#rows}}\n<td title=\"{{comment}}\">{{plugin.fw}}</td>\n{{/rows}}\n"
    filled = fill(text, RUN, [row(comment='"<script>|')], suffix=".html", fields=lambda _row: {"fw": "a<b"})
    assert filled == 'ok\n<td title="&quot;&lt;script&gt;|">a&lt;b</td>\n'


def test_plugin_fields_come_from_the_run_and_inside_a_block_from_the_row():
    text = "{{status}} {{plugin.where}}\n{{#rows}}\n{{case_id}} {{plugin.where}}\n{{/rows}}\n"
    filled = fill(text, RUN, [row(), PASSED], fields=lambda given: {"where": given["round"] if given else "run"})
    assert filled == "ok run\nA 1\nB 1\n"


@pytest.mark.parametrize(("text", "problem"), [
    ("{{status}}\n\n{{x}}\n", "line 3: unknown field {{x}}"),
    ("{{status}} {{case_id}}\n", "line 1: unknown field {{case_id}}"),
    ("{{status}}\n{{#failures}}\n{{x}}\n{{/failures}}\n", "line 3: unknown field {{x}}"),
    ("{{status}}\n{{#rows}}\nx\n", "line 2: {{#rows}} is never closed"),
    ("{{status}}\n{{/rows}}\n", "line 2: {{/rows}} has no opening line"),
    ("{{status}}\n{{#rows}}\n{{/failures}}\n", "line 3: {{/failures}} has no opening line"),
    ("{{status}}\n{{#rows}}\n{{#failures}}\n", "line 3: {{#failures}} inside {{#rows}}"),
    ("all good\n", "{{status}} is not used; an unfinished run could look finished"),
    ("{{#rows}}\n{{status}}\n{{/rows}}\n", "{{status}} is not used; an unfinished run could look finished"),
    ("x\n{{#failures}}\n{{status}}\n{{/failures}}\n", "{{status}} is not used; an unfinished run could look finished"),
])
def test_a_template_that_cannot_be_filled_names_the_line_also_without_a_row(text, problem):
    with pytest.raises(TemplateError) as caught:
        fill(text, RUN, [])
    assert str(caught.value) == problem


def test_report_fields_gets_a_copy_of_the_row():
    rows = [row()]
    fill("{{status}}", RUN, rows, fields=lambda given: given.clear() or {} if given else {})
    assert rows == [row()]


def own(folder, name="own.md", text="{{status}} {{overall}}\n"):
    (folder / name).write_text(text, encoding="utf-8")
    return lambda: folder / name


@pytest.mark.parametrize("suffix", [".md", ".html"])
def test_an_own_template_replaces_the_built_in_report(tmp_path, suffix):
    path, problem = write_report(tmp_path, RUN, [PASSED], template=own(tmp_path, f"own{suffix}"))
    assert (path.name, problem) == (f"report{suffix}", "")
    assert path.read_text(encoding="utf-8") == "ok FAIL\n"


def test_without_a_template_the_built_in_report_is_written(tmp_path):
    path, problem = write_report(tmp_path, RUN, [PASSED], template=lambda: None, note="see <log>")
    assert (path.name, problem) == ("report.md", "")
    assert path.read_text(encoding="utf-8") == fill(DEFAULT_TEMPLATE, RUN, [PASSED]) + "\nsee &lt;log&gt;\n"


@pytest.mark.parametrize(("name", "text", "fields", "problem"), [
    ("own.md", "{{nope}}{{status}}", None, "own.md: line 1: unknown field {{nope}}"),
    ("own.txt", "{{status}}", None, "own.txt: a template must end in .md or .html"),
    ("own.md", "{{status}}", lambda _row: ["fw"], "own.md: report_fields must return a mapping, got list"),
    ("own.md", "{{status}}", lambda _row: 1 / 0, "own.md: ZeroDivisionError"),
])
def test_a_broken_template_gives_the_built_in_report_that_says_why(tmp_path, name, text, fields, problem):
    path, given = write_report(tmp_path, RUN, [PASSED], template=own(tmp_path, name, text), fields=fields)
    assert (path.name, given) == ("report.md", problem)
    assert path.read_text(encoding="utf-8") == fill(DEFAULT_TEMPLATE, RUN, [PASSED]) + f"\nTemplate not used. {problem}\n"
