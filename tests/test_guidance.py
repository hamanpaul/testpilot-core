"""The guidance in the wheel is complete, current and true: its examples are run here (#74)."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import zipfile
from dataclasses import fields
from pathlib import Path
from textwrap import dedent

import pytest
import yaml
from demo import make_plugin, only_run, run
from packaging.specifiers import SpecifierSet
from test_core_neutrality import FORBIDDEN

from testpilot import api
from testpilot.core.run_context import CaseRunRecord
from testpilot.reporting.result_table import ROW_FIELDS, RUN_FIELDS, fill

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "testpilot-plugin-authoring"
GUIDE = ROOT / "docs" / "plugin-dev-guide.md"
MIGRATION = ROOT / "docs" / "migration-2.0.md"
BLOCK = re.compile(r"(?:^<!-- (file|append|run)(?:: (\S+))? -->\n)?^```(\w*)\n(.*?)^```$", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"\]\((?!https?:)([^)#\s]+)")

REMOVED = re.findall(
    r"\w+",
    "CaptureRolePlanRequest EffectiveRolePlan ExportRequest ExportResult PrepareRunAfterCaptureContext "
    "PrepareRunGateEvidence PrepareRunGateOutcome PrepareRunGateResult RolePlanIdentity RolePlanOptionRequest "
    "RolePlanProviderOption RunBackend RunCapability RunHandle StubTransport TransportBase case_band_results "
    "case_d_number create_transport excel_adapter overall_case_status resolve_serialwrap_binary",
)
# What a 1.x reporter could read from the run and from each of its cases, and 2.0 no longer has.
REMOVED_REPORTER_FIELDS = (
    "fw_ver fw_ver_source dut_log_path sta_log_path timing_rows agent_trace_count run_started_monotonic "
    "run_started_at_iso first_case_started_monotonic first_case_started_at_iso version_manifest "
    "source_row seq_start seq_end drift dut_log_lines sta_log_lines"
).split()


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def section(text: str, start: str, end: str) -> str:
    return text.split(start, 1)[1].split(end, 1)[0]


def first_column(table: str) -> set[str]:
    """The names in backticks in the first column of a Markdown table."""
    cells = [line.split("|")[1] for line in table.splitlines() if line.startswith("| `")]
    return {name for cell in cells for name in re.findall(r"`(\w+)`", cell)}


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    """A folder with the built wheel, click and yaml, and a ``testpilot`` command that sees nothing else."""
    base = tmp_path_factory.mktemp("installed")
    build(ROOT, base)
    for name in ("click", "yaml"):
        (base / "site" / name).symlink_to(Path(importlib.util.find_spec(name).origin).parent)
    command = base / "bin" / "testpilot"
    command.parent.mkdir()
    command.write_text(f'#!/bin/sh\nPYTHONPATH="{base}/site" exec "{sys.executable}" -S -m testpilot.cli "$@"\n')
    command.chmod(0o755)
    return base


def build(project: Path, base: Path) -> None:
    subprocess.run(["uv", "build", "-q", "--wheel", "-o", str(base / "wheels"), str(project)], check=True)
    for wheel in (base / "wheels").glob("*.whl"):
        zipfile.ZipFile(wheel).extractall(base / "site")
        wheel.unlink()


def shell(installed: Path, folder: Path, script: str) -> str:
    """Run *script* the way an author would type it, and return everything it prints."""
    env = {**os.environ, "HOME": str(folder), "XDG_CONFIG_HOME": str(folder), "PYTHONDONTWRITEBYTECODE": "1"}
    env["PATH"] = f"{installed / 'bin'}:{env['PATH']}"
    done = subprocess.run(
        ["bash", "-c", script], cwd=folder, env=env, text=True, timeout=60, check=False,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    return done.stdout


def packaged(installed: Path) -> Path:
    return installed / "site" / "testpilot" / "_skills" / SKILL.name


def test_wheel_only_agent_path(installed, tmp_path):
    """Every block of the guide marked as runnable, in order, with nothing but the wheel."""
    printed, ran = "", 0
    for kind, name, language, body in BLOCK.findall(read(packaged(installed) / "references" / GUIDE.name)):
        if kind == "file":
            (tmp_path / name).write_text(body, encoding="utf-8")
        elif kind == "append":
            with (tmp_path / name).open("a", encoding="utf-8") as stream:
                stream.write("\n" + body)
        elif kind == "run":
            printed, ran = shell(installed, tmp_path, body), ran + 1
        elif printed and language == "text":
            for line in filter(None, body.splitlines()):
                pattern = ".*".join(map(re.escape, line.split("…")))
                assert re.search(f"^{pattern}$", printed, re.MULTILINE), f"{line!r} not in:\n{printed}"
            printed = ""
    assert ran >= 5


def test_template_is_a_working_project(installed, tmp_path):
    """Built from the wheel's own copy and installed, the template runs and does not pass by itself."""
    project = tmp_path / "my_plugin"
    shell(installed, tmp_path, 'cp -r "$(dirname "$(testpilot skill)")/assets/plugin-template" my_plugin')
    build(project, installed)
    printed = shell(installed, tmp_path, "testpilot list-plugins; testpilot list-cases my_plugin; testpilot run my_plugin")
    assert "example-001" in printed and "my_plugin: FAIL (ok)" in printed
    report = read(next(tmp_path.glob("plugins/my_plugin/reports/*/report.md")))
    assert "FailConfig): the template does not drive a target yet" in report


def test_guidance_links_resolve_in_wheel(installed):
    documents = list(packaged(installed).rglob("*.md"))
    assert {"SKILL.md", GUIDE.name, MIGRATION.name, "README.md", "report-template.md"} <= {d.name for d in documents}
    for document in documents:
        text = read(document)
        paths = LINK.findall(text) + re.findall(r"`((?:assets|references)/[\w./-]+)`", text)
        base = packaged(installed)
        missing = [path for path in paths if not ((document.parent / path).exists() or (base / path).exists())]
        assert missing == [], document.name


def test_guidance_is_domain_neutral(installed):
    """Every file of the wheel: core, installer, manifest, skill, and README.md as METADATA."""
    files = [path for path in (installed / "site").glob("testpilot*/**/*") if path.is_file() and path.name != MIGRATION.name]
    assert {"METADATA", "install.sh", "install-manifest.yaml", "SKILL.md", GUIDE.name} <= {path.name for path in files}
    assert [(path.name, match.group()) for path in files for match in FORBIDDEN.finditer(read(path))] == []


def test_api_version_in_guidance_is_current():
    for path in (GUIDE, SKILL / "SKILL.md", ROOT / "plugins/_template/plugin.py", *ROOT.glob("examples/**/plugin.py")):
        assert set(re.findall(r'api_version = "([\d.]+)"', read(path))) <= {api.API_VERSION}, path
    assert f'api_version = "{api.API_VERSION}"' in read(GUIDE)


def test_guide_covers_public_api():
    guide = read(GUIDE)
    members = [name for name in vars(api.PluginBase) if not name.startswith("_")]
    assert [name for name in (*api.__all__, *members) if not re.search(rf"`[^`\n]*\b{name}\b", guide)] == []
    assert first_column(section(guide, "## 16. ", "\n**")) == set(api.__all__)


def test_dependency_pin_accepts_current_core():
    for path in (GUIDE, SKILL / "assets/plugin-template/pyproject.toml"):
        pins = re.findall(r'"testpilot-core([^"]+)"', read(path))
        assert pins and all(SpecifierSet(pin).contains(read(ROOT / "VERSION").strip()) for pin in pins), path


def test_report_fields_match():
    guide = read(GUIDE)
    assert first_column(section(guide, "**整個 run 的欄位**", "**每列的欄位**")) == set(RUN_FIELDS)
    assert first_column(section(guide, "**每列的欄位**", "\n- ")) == set(ROW_FIELDS)
    row = {name: "x" for name in ROW_FIELDS} | {"duration_seconds": 1.0}
    assert "| x | 1.0 s | x |" in fill(read(SKILL / "assets/report-template.md"), {"status": "ok"}, [row])


def test_guide_python_blocks_compile():
    """Every Python block parses and imports only names that exist."""
    documents = "".join(map(read, (GUIDE, SKILL / "SKILL.md", MIGRATION)))
    trees = [ast.parse(dedent(body)) for _, _, language, body in BLOCK.findall(documents) if language == "python"]
    imports = [node for tree in trees for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    from_core = [node for node in imports if node.module.partition(".")[0] == "testpilot"]
    assert {node.module for node in from_core} == {"testpilot.api"}
    assert {name.name for node in from_core for name in node.names} <= set(api.__all__)


def recorded(folder: Path, **step_result: object) -> list[object]:
    """What core keeps of one step result: the row and the trace, without times."""
    folder.mkdir()
    result = run(make_plugin(folder, execute_step={"success": True, "output": "o", **step_result}), folder)
    trace = json.loads(read(only_run(folder) / "agent_trace" / "A.json"))
    return [result["results"][0]["result_type"], trace["attempts"][0]["commands"], trace["attempts"][0]["outputs"]]


def test_guide_teaches_the_fields_core_reads(tmp_path):
    other = {
        "success": False, "output": "p", "command": "y", "outcome": "unknown", "transport_result": {"partial": True},
    }
    assert first_column(section(read(GUIDE), "### Step 的結果", "`evaluate()` 的 `results`")) == set(other)
    plain = recorded(tmp_path / "plain")
    for name, value in other.items():
        assert recorded(tmp_path / name, **{name: value}) != plain, name
    assert recorded(tmp_path / "own", captured={"partial": True}, timing=1.0) == plain


def test_every_receipt_the_guide_names_ends_the_run(tmp_path):
    named = re.findall(r"`(\w+: \w+)`", section(read(GUIDE), "但 core 只認得這些寫法", "。"))
    assert len(named) == 9
    for number, receipt in enumerate(named):
        folder = tmp_path / str(number)
        folder.mkdir()
        plugin = make_plugin(folder, execute_step={"success": True, "transport_result": yaml.safe_load(receipt)})
        assert run(plugin, folder)["status"] == "aborted", receipt


def test_what_a_reporter_receives_is_written_down():
    left = {field.name for field in (*fields(api.RunResult), *fields(CaseRunRecord))}
    assert not left & set(REMOVED_REPORTER_FIELDS)
    row = next(line for line in read(MIGRATION).splitlines() if line.startswith("| Reporter 收到的"))
    assert [name for name in REMOVED_REPORTER_FIELDS if f"`{name}`" not in row] == []
    listed = section(read(GUIDE), "- `RunResult` 有", "`cases` 的每一項")
    assert set(re.findall(r"`(\w+)`", listed)) == {field.name for field in fields(api.RunResult)}


def test_migration_guide_names_every_removed_symbol():
    assert not set(REMOVED) & set(api.__all__)
    rows = dict(re.findall(r"^\| `(\w+)`[^|]*\| (.+?) \|", read(MIGRATION), re.MULTILINE))
    assert [name for name in REMOVED if not rows.get(name)] == []


@pytest.mark.parametrize(("document", "rule"), [
    (GUIDE, "自己的 `prepare_run()` 要以 `super().prepare_run(case_ids)` 開始"),
    (GUIDE, "連結資料夾（symlink）不會展開"),
    (GUIDE, "第二個最上層 package，在路徑模式與 editable 安裝下不在 hash 也不在 git 狀態裡"),
    (GUIDE, "隱藏檔（名稱以 `.` 開頭）永遠不算進 hash"),
    (GUIDE, "例外的文字會原樣寫進報表"),
    (GUIDE, "`{{#failures}}` 區塊可以用只有失敗列才有的欄位"),
    (GUIDE, "Core 自己不寫入任何憑證，但記錄保存 CLI 送出的內容"),
    (GUIDE, "agent 從 mount 表看得到 host 的路徑"),
    (GUIDE, "磁碟滿或資料夾不能寫時，這份記錄會缺少"),
    (GUIDE, "core 2.0 從不呼叫這兩個 hook。改用 `request_takeover()`"),
    (GUIDE, "要原樣傳入選到的 case"),
    (GUIDE, "第二次成功，結果就是 `Pass`"),
    (GUIDE, "從資料夾安裝（`pip install ./my_plugin`）則一律是 `false`"),
    (GUIDE, "`run_pipeline(case, topology)` 只給 plugin 自己的單元測試用"),
    (GUIDE, "最後一次嘗試選的動作不會執行"),
    (GUIDE, "在這兩個 hook 裡 `fail()` 沒有作用"),
    (GUIDE, "會改名為 `testbed.yaml.bak`"),
    (GUIDE, "`run_plugin_cases()` 不會返回"),
    (MIGRATION, "`run_plugin_cases()` 執行完會返回 | 不再返回"),
    (MIGRATION, "只依每列的 `result`（`Pass`／`Fail`）或 `diagnostic_status` 計數"),
    (MIGRATION, "Core 不再安裝 serialwrap"),
    (MIGRATION, "設定 `SERIALWRAP_BIN` 或 `PATH`"),
    (MIGRATION, "執行新版的 `install.sh`，不是 `testpilot --update`"),
])
def test_known_limits_are_written_down(document, rule):
    """These rules have no code behind them, so only a sentence tells the author."""
    assert rule in read(document)
