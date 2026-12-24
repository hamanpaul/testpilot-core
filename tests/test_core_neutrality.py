"""Core stays a generic framework: no board layer, no product words, two dependencies (#72)."""
from __future__ import annotations

import ast
from pathlib import Path
import re
import sys
import tomllib

import pytest

from tests.demo import case, make_plugin, run

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "src" / "testpilot"
WORDS = {
    "serialwrap": "serialwrap", "minicom": "minicom", r"com\d+": "COM0", "dut": "DUT", "sta": "sta",
    "bands?": "bands", "wi-?fi": "Wi-Fi", "llapi": "wifi_llapi", "[256]g": "6G", "24g": "24g", r"2\.4g": "2.4G",
    "uart": "UART", "fw[_ -]?ver(?:sion)?": "dut_fw_ver", "firmware[_ -]?version": "firmware version",
    "xlsx?": "report.xlsx", "openpyxl": "openpyxl", "copilot[_-]?sdk": "github-copilot-sdk", "azure": "Azure",
    "ssh": "ssh", "adb": "adb", "2g4": "2g4", "[256] ?ghz": "5 GHz",
}
FORBIDDEN = re.compile(rf"(?<![A-Za-z0-9])(?:{'|'.join(WORDS)})(?![A-Za-z0-9])|/dev/tty", re.IGNORECASE)
SUFFIXES = {".py", ".md", ".yaml", ".html", ".json", ".toml"}


def test_core_names_no_board_layer_and_no_product():
    hits = [
        f"{path.relative_to(CORE)}:{number}: {match.group()}"
        for path in sorted(CORE.rglob("*")) if path.suffix in SUFFIXES
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        for match in FORBIDDEN.finditer(line)
    ]
    assert hits == []
    assert not [name for name in ("transport", "runtime") if (CORE / name).exists()]


@pytest.mark.parametrize("text", [*WORDS.values(), "/dev/ttyUSB0", "dut_log_path", "capture_dut"])
def test_guard_finds_every_word(text):
    assert FORBIDDEN.search(f"x = '{text}'")


@pytest.mark.parametrize("text", ["status", "command", "standard", "abandoned", "complete", "256gb", "output"])
def test_guard_leaves_ordinary_words_alone(text):
    assert not FORBIDDEN.search(text)


def test_core_needs_only_click_and_pyyaml():
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    assert sorted(re.match(r"[\w-]+", item).group().lower() for item in declared) == ["click", "pyyaml"]
    imported = set()
    for path in CORE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {alias.name.partition(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                imported.add(node.module.partition(".")[0])
    assert imported - set(sys.stdlib_module_names) == {"testpilot", "click", "yaml"}


@pytest.mark.parametrize("where", [(), ("metadata",), ("result",)])
def test_a_receipt_core_was_not_handed_is_data_of_the_plugin(tmp_path, where):
    extra = {"transport": "link", "cmd_id": "1", "status": "accepted", "partial": True}
    for key in reversed(where):
        extra = {key: extra}
    plugin = make_plugin(tmp_path, [case("A", "one", "two")], execute_step={"success": True, **extra})
    result = run(plugin, tmp_path)
    assert (result["overall"], plugin.calls.count("execute_step:A")) == ("PASS", 2)


def test_a_receipt_under_transport_result_ends_the_run(tmp_path):
    receipt = {"cmd_id": "1", "status": "accepted"}
    plugin = make_plugin(tmp_path, [case("A", "one", "two"), case("B")], execute_step={"success": True, "transport_result": receipt})
    result = run(plugin, tmp_path)
    assert result["status"] == "aborted" and result["overall"] != "PASS"
    assert plugin.calls.count("execute_step:A") == 1 and "setup_env:B" not in plugin.calls
