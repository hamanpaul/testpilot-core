"""A plugin that misbehaves on request. CORE_PROBE holds the behaviour as JSON.

It writes its own hook log, so a check never has to trust what core reports.
"""
import json, os, pathlib, signal, time
from testpilot.api import API_VERSION, PluginBase

DO = json.loads(os.environ["CORE_PROBE"])
LOG = pathlib.Path(os.environ["CORE_PROBE_LOG"])
OLD = API_VERSION.startswith("1.")


class Runner:  # the released core only runs cases through a plugin-owned runner
    def __init__(self, plugin): self.plugin = plugin
    def run(self, orchestrator, plugin_name, case_ids, dut_fw_ver, provider_config):
        rows = [(c["id"], self.plugin.run_pipeline(c, None)) for c in self.plugin.discover_cases()]
        return {"rows": [[i, bool(o["verdict"])] for i, o in rows]}


class Plugin(PluginBase):
    name = "core_probe"
    api_version = DO.get("api_version", API_VERSION) or None
    plugin_root = pathlib.Path(__file__).parent
    def _do(self, hook, case, default):
        attempt = case.get("_attempt_index", 1)
        with LOG.open("a") as f: f.write(f"{case['id']}.{hook}.{attempt}\n")
        todo = DO.get(f"{case['id']}.{hook}.{attempt}", DO.get(f"{case['id']}.{hook}", DO.get(hook, default)))
        if isinstance(todo, dict) and "raise" in todo: raise RuntimeError(todo["raise"])
        if isinstance(todo, dict) and "unknown" in todo:
            from testpilot.api import OutcomeUnknown
            raise OutcomeUnknown(todo["unknown"])
        if todo == "SIGINT": os.kill(os.getpid(), signal.SIGINT); time.sleep(5)
        return todo
    def discover_cases(self):
        return [{"id": i, "name": i, "steps": [{"id": "s", "command": "x"}], **DO.get("case", {})} for i in DO.get("cases", ["a"])]
    def setup_env(self, case, topology): return self._do("setup_env", case, True)
    def verify_env(self, case, topology): return self._do("verify_env", case, True)
    def execute_step(self, case, step, topology): return self._do("execute_step", case, {"success": True, "output": "ok"})
    def evaluate(self, case, results): return self._do("evaluate", case, True)
    def teardown(self, case, topology): return self._do("teardown", case, None)
    def create_runner(self): return Runner(self) if OLD else None
    def report_template(self):
        t = DO.get("template"); return pathlib.Path(t) if t else None
    def report_fields(self, record=None): return DO.get("fields", {})
