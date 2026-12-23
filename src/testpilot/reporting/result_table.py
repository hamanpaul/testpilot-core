"""Fill a text report: the built-in Markdown table or a plugin's own template."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import html
from pathlib import Path
import re
from typing import Any

RUN_FIELDS = (
    "plugin_name", "run_id", "started_at", "finished_at", "status", "overall", "reason", "not_run", "rounds",
    "agent_cases",
)
ROW_FIELDS = ("case_id", "duration", "round", "result", "result_type", "comment")
SUFFIXES = (".md", ".html")
_MARK = re.compile(r"\{\{([^{}]*)\}\}")
_BLOCK = re.compile(r"\{\{([#/])(rows|failures)\}\}")

DEFAULT_TEMPLATE = """\
# {{plugin_name}}

- Overall: {{overall}}
- Status: {{status}}
- Reason: {{reason}}
- Rounds: {{rounds}}
- Not run: {{not_run}}
- Agent took over: {{agent_cases}}
- Run: {{run_id}}
- Started: {{started_at}}
- Finished: {{finished_at}}

| Case ID | Duration | Round | Result | Result type |
|---|---|---|---|---|
{{#rows}}
| {{case_id}} | {{duration}} | {{round}} | {{result}} | {{result_type}} |
{{/rows}}

## Failures

{{#failures}}
- {{case_id}} (round {{round}}, {{result_type}}): {{comment}}
{{/failures}}
"""


class TemplateError(Exception):
    """The plugin template cannot be used; the message names the line."""


def _cell(value: Any, suffix: str) -> str:
    text = "—" if value in ("", None) else str(value)
    if suffix == ".html":
        return html.escape(text)
    text = html.escape(text, quote=False).replace("\\", "\\\\").replace("|", "\\|")
    return re.sub(r"\s*[\r\n]+\s*", "<br>", text)


def _run_values(run: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    values = {name: run.get(name, "") for name in RUN_FIELDS}
    counts = run.get("round_counts") or {}
    values["rounds"] = f"{sum(counts.values())} ({', '.join(f'{n} {kind}' for kind, n in counts.items())})"
    values["not_run"] = ", ".join(run.get("unfinished_case_ids") or [])
    values["agent_cases"] = ", ".join(f"{row['case_id']} ({row['agent']})" for row in rows if row.get("agent"))
    return values


def _row_values(row: Mapping[str, Any]) -> dict[str, Any]:
    return {**{name: row.get(name, "") for name in ROW_FIELDS}, "duration": f"{row['duration_seconds']:.1f} s"}


def _plugin_values(fields: Callable[[Any], Any] | None, row: Any) -> dict[str, Any]:
    if fields is None:
        return {}
    given = fields(None if row is None else dict(row))
    if not isinstance(given, Mapping):
        raise TemplateError(f"report_fields must return a mapping, got {type(given).__name__}")
    return {f"plugin.{name}": value for name, value in given.items()}


def _line(text: str, number: int, values: Mapping[str, Any], suffix: str) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1).strip()
        if name not in values:
            raise TemplateError(f"line {number}: unknown field {{{{{name}}}}}")
        return _cell(values[name], suffix)

    return _MARK.sub(replace, text)


def fill(
    text: str,
    run: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    suffix: str = ".md",
    fields: Callable[[Any], Any] | None = None,
) -> str:
    """Fill *text*. A block marker stands alone on its line and repeats the lines up to its end."""
    outside = re.sub(r"(?s)\{\{#(rows|failures)\}\}.*?\{\{/\1\}\}", "", text)
    if not any(match.group(1).strip() == "status" for match in _MARK.finditer(outside)):
        raise TemplateError("{{status}} is not used; an unfinished run could look finished")
    base = {**_run_values(run, rows), **_plugin_values(fields, None)}
    filled = [{**base, **_row_values(row), **_plugin_values(fields, row)} for row in rows]
    blocks = {
        "rows": filled,
        "failures": [values for values, row in zip(filled, rows) if row["result"] != "Pass"],
    }
    out: list[str] = []
    name, opened, body = "", 0, []
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        mark = _BLOCK.fullmatch(line.strip())
        if mark is None:
            if name:
                body.append((number, line))
            else:
                out.append(_line(line, number, base, suffix))
        elif mark.group(1) == "#":
            if name:
                raise TemplateError(f"line {number}: {{{{#{mark.group(2)}}}}} inside {{{{#{name}}}}}")
            name, opened, body = mark.group(2), number, []
        elif mark.group(2) != name:
            raise TemplateError(f"line {number}: {{{{/{mark.group(2)}}}}} has no opening line")
        else:
            # A wrong name must be found even when there is no row to fill.
            sample = {**base, **dict.fromkeys(ROW_FIELDS, "")}
            for at, inner in body:
                _line(re.sub(r"\{\{\s*plugin\.[^{}]*\}\}", "", inner), at, sample, suffix)
            out += [_line(inner, at, values, suffix) for values in blocks[name] for at, inner in body]
            name = ""
    if name:
        raise TemplateError(f"line {opened}: {{{{#{name}}}}} is never closed")
    return "".join(out)


def write_report(
    directory: Path,
    run: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    template: Callable[[], Any] | None = None,
    fields: Callable[[Any], Any] | None = None,
    note: str = "",
) -> tuple[Path, str]:
    """Write the report and return (path, why the template was not used or "")."""
    problem, name = "", "report_template"
    try:
        given = template() if template is not None else None
        if given is not None:
            source = Path(given)
            name = source.name
            if source.suffix not in SUFFIXES:
                raise TemplateError("a template must end in .md or .html")
            text = fill(source.read_text(encoding="utf-8"), run, rows, suffix=source.suffix, fields=fields)
            path = directory / f"report{source.suffix}"
            path.write_text(text, encoding="utf-8", errors="backslashreplace")
            return path, ""
    except TemplateError as exc:
        problem = f"{name}: {exc}"
    except Exception as exc:
        problem = f"{name}: {type(exc).__name__}"
    if problem:
        note = f"Template not used. {problem}"
    text = fill(DEFAULT_TEMPLATE, run, rows)
    path = directory / "report.md"
    path.write_text(f"{text}\n{_cell(note, '.md')}\n" if note else text, encoding="utf-8", errors="backslashreplace")
    return path, problem
