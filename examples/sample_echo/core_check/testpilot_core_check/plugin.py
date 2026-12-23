"""Validates testpilot-core: every case starts a second core with a misbehaving plugin."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from testpilot.api import PluginBase, load_cases_dir
from testpilot_core_check.judge import problems

HERE = Path(__file__).parent


class Plugin(PluginBase):
    api_version = "2.0"  # raised together with the pin in pyproject.toml

    @property
    def name(self):
        return "core_check"

    def discover_cases(self):
        return load_cases_dir(self.cases_dir)

    def prepare_run(self, case_ids):
        """The control case fails on purpose, so it only runs when it is named."""
        prepared = super().prepare_run(case_ids)
        if not case_ids:
            prepared.cases = [case for case in prepared.cases if not case["id"].startswith("control")]
        return prepared

    def execute_step(self, case, step, topology):
        with tempfile.TemporaryDirectory() as work:
            facts = run_probe(Path(work), case["probe"])
        keep = os.environ.get("CORE_CHECK_EVIDENCE")
        if keep:
            Path(keep, f"{case['id']}.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
        return {"success": True, "output": json.dumps(facts)}

    def evaluate(self, case, results):
        bad = problems(case["expect"], json.loads(results["steps"]["probe"]["output"]))
        for line in bad:
            print(f"{case['id']}: {line}")
        return not bad


def run_probe(work, probe):
    """Run core on the probe plugin in *work* and return what an outsider can see."""
    trap = work / "bin"
    trap.mkdir()
    (work / "root").mkdir()
    serialwrap = trap / "serialwrap"
    serialwrap.write_text(f'#!/bin/sh\necho "$@" >> {work}/serialwrap.log\nexit 1\n')
    serialwrap.chmod(0o755)
    for name, text in probe["files"].items():
        (work / name).write_text(text, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "testpilot.cli", "--root", str(work / "root"), str(HERE / "probe"), *probe["args"]],
        cwd=work, capture_output=True, text=True, timeout=60, check=False,
        env={
            **os.environ, "PATH": f"{trap}:/usr/bin:/bin", "SERIALWRAP_BIN": str(serialwrap),
            "CORE_PROBE": json.dumps(probe["do"]).replace("@WORK@", str(work)),
            "CORE_PROBE_LOG": str(work / "hooks"),
        },
    )
    runs = sorted((work / "root").rglob("run.json"))
    rows = [json.loads(line) for run in runs for line in _read(run.with_name("results.jsonl")).splitlines()]
    return {
        "exit": done.returncode,
        "output": done.stdout + done.stderr,
        "hooks": _read(work / "hooks").split(),
        "serialwrap_calls": _read(work / "serialwrap.log").splitlines(),
        "status": [json.loads(_read(run))["status"] for run in runs],
        "rows": [[row["case_id"], row["round"], row["result"], row["result_type"]] for row in rows],
        "report": "\n".join(_read(run.with_name("report.md")) for run in runs),
    }


def _read(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""
