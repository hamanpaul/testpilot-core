"""Validates testpilot-core: every case starts a second core with a misbehaving plugin."""
import json, os, pathlib, subprocess, sys, tempfile
from testpilot.api import PluginBase, case_matches_requested_ids, load_cases_dir
from testpilot_core_check.judge import problems

HERE = pathlib.Path(__file__).parent


class Plugin(PluginBase):
    name = "core_check"
    api_version = "1.2"  # raised together with the pin in pyproject.toml

    def discover_cases(self):
        return load_cases_dir(self.cases_dir)

    def execute_step(self, case, step, topology):
        with tempfile.TemporaryDirectory() as work:
            facts = run_probe(pathlib.Path(work), case["probe"])
        return {"success": True, "output": json.dumps(facts), "captured": facts, "timing": 0.0}

    def evaluate(self, case, results):
        facts = json.loads(results["steps"]["probe"]["output"])
        keep = os.environ.get("CORE_CHECK_EVIDENCE")
        if keep:
            pathlib.Path(keep, f"{case['id']}.json").write_text(json.dumps(
                {"expect": case["expect"], "facts": facts, "control": case.get("control", False)}, indent=1))
        return not problems(case["expect"], facts)

    def create_runner(self):  # goes away when the pin is raised to SDK 2.0
        return Runner(self)


def run_probe(work, probe):
    trap = work / "bin"; trap.mkdir()
    (trap / "serialwrap").write_text(f"#!/bin/sh\necho \"$@\" >> {work}/serialwrap.log\nexit 1\n")
    (trap / "serialwrap").chmod(0o755)
    for name, text in probe.get("files", {}).items(): (work / name).write_text(text)
    do = json.dumps(probe["do"]).replace("@WORK@", str(work))
    (work / "root").mkdir()
    env = {**os.environ, "CORE_PROBE": do, "CORE_PROBE_LOG": str(work / "hooks"),
           "SERIALWRAP_BIN": str(trap / "serialwrap"), "PATH": f"{trap}:/usr/bin:/bin"}
    done = subprocess.run([sys.executable, "-m", "testpilot.cli", "--root", str(work / "root"),
                           str(HERE / "probe"), *probe.get("args", [])],
                          cwd=work, env=env, capture_output=True, text=True, timeout=60)
    read = lambda p: p.read_text() if p.is_file() else ""
    runs = sorted((work / "root").rglob("run.json"))
    rows = [json.loads(line) for r in runs for line in read(r.with_name("results.jsonl")).splitlines()]
    return {
        "exit": done.returncode, "output": done.stdout + done.stderr,
        "hooks": read(work / "hooks").split(), "serialwrap_calls": read(work / "serialwrap.log").splitlines(),
        "status": [json.loads(read(r))["status"] for r in runs],
        "rows": [[r["case_id"], r["round"], r["result"], r["result_type"]] for r in rows],
        "report": "\n".join(read(r.with_name("report.md")) for r in runs),
    }


class Runner:
    def __init__(self, plugin): self.plugin = plugin
    def run(self, orchestrator, plugin_name, case_ids, dut_fw_ver, provider_config):
        wanted = set(case_ids or [])
        cases = [c for c in self.plugin.discover_cases()
                 if (case_matches_requested_ids(c, wanted) if wanted else not c.get("control"))]
        rows = {c["id"]: self.plugin.run_pipeline(c, None)["verdict"] for c in cases}
        return {"overall": "PASS" if rows and all(v is True for v in rows.values()) else "FAIL", "results": rows}
