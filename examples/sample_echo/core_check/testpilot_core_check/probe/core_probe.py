"""A plugin that misbehaves on request. CORE_PROBE holds the behaviour as JSON.

It writes its own hook log, so a check never has to trust what core reports.
"""

import asyncio
import json
import os
from pathlib import Path
import signal
import time

from testpilot.api import API_VERSION, OutcomeUnknown, PluginBase

DO = json.loads(os.environ["CORE_PROBE"])
LOG = Path(os.environ["CORE_PROBE_LOG"])


class Plugin(PluginBase):
    name = "core_probe"
    api_version = DO.get("api_version", API_VERSION) or None

    def _do(self, hook, case, default):
        """Log the call, then do what CORE_PROBE says for this case and attempt."""
        key, attempt = f"{case['id']}.{hook}", case.get("_attempt_index", 1)
        with LOG.open("a", encoding="utf-8") as log:
            log.write(f"{key}.{attempt}\n")
        todo = DO.get(f"{key}.{attempt}", DO.get(key, DO.get(hook, default)))
        if isinstance(todo, dict) and "raise" in todo:
            raise RuntimeError(todo["raise"])
        if isinstance(todo, dict) and "unknown" in todo:
            raise OutcomeUnknown(todo["unknown"])
        if todo == "SIGINT":
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(5)
        if todo == "CANCEL":
            raise asyncio.CancelledError
        return todo

    @property
    def plugin_root(self):
        return Path(DO.get("plugin_root", Path(__file__).parent))

    def discover_cases(self):
        step = {"id": "s", "command": "x"}
        return [{"id": name, "name": name, "steps": [step], **DO.get("case", {})} for name in DO.get("cases", ["a"])]

    def setup_env(self, case, topology):
        return self._do("setup_env", case, True)

    def verify_env(self, case, topology):
        return self._do("verify_env", case, True)

    def execute_step(self, case, step, topology):
        return self._do("execute_step", case, {"success": True, "output": "ok"})

    def evaluate(self, case, results):
        return self._do("evaluate", case, True)

    def teardown(self, case, topology):
        return self._do("teardown", case, None)

    def build_remediation_decision(self, case, snapshot, topology, **_more):
        return {"summary": "x", "actions": [{"executor_key": "x", "safety_class": "safe_env"}]}

    def execute_remediation(self, case, decision, topology):
        return self._do("execute_remediation", case, {"success": True})

    def project_hook_payload(self, hook_name, payload):
        payload["data"].update({key: "" for key in DO.get("hide", ()) if key in payload["data"]})
        return payload

    def create_runner(self):
        return RebuildsCases() if "rebuild" in DO else None

    def report_template(self):
        return Path(DO["template"]) if "template" in DO else None

    def report_fields(self, row):
        return DO.get("fields", {})


class RebuildsCases:
    """A runner that forgets the steps of the cases it runs."""

    def run(self, context):
        for case in context.cases:
            context.run_case({"id": case["id"]})
