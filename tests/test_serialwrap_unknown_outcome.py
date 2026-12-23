"""Unknown accepted-command outcomes must not trigger writes or case replay."""

import pytest

from testpilot.core.execution_engine import ExecutionEngine


@pytest.mark.parametrize("where", ["step", "setup"])
@pytest.mark.parametrize("evidence", [
    {"outcome": "unknown", "non_replayable": True, "retryable": False, "cmd_id": "accepted"},
    {"partial": True, "non_replayable": True, "input_integrity": "uncertain", "cmd_id": "accepted"},
    {"ambiguous": True, "cmd_id": "accepted"},
])
def test_unknown_outcome_stops_retry_and_cleanup(where, evidence):
    class Plugin:
        setups = 0
        teardowns = 0
        def setup_env(self, case, **kw):
            self.setups += 1
            if where == "setup":
                case["_last_failure"] = {
                    "case_id": case["id"],
                    "attempt_index": case["_attempt_index"],
                    "metadata": evidence,
                }
                return False
            return True
        def verify_env(self, *a, **k):
            return True
        def execute_step(self, *a, **k):
            return {"success": False, "output": "pending", "transport_result": evidence}
        def teardown(self, *a, **k):
            self.teardowns += 1
    plugin = Plugin()
    result = ExecutionEngine({}).execute_with_retry(
        plugin=plugin, case={"id": "D001", "steps": [{"id": "s", "command": "mutate"}]},
        runner={}, execution_policy={"retry": {"max_attempts": 3}})
    assert plugin.setups == 1
    assert plugin.teardowns == 0
    assert result.abort_run is True
    assert result.abort_reason == "command_outcome_unknown"
    assert result.attempts_used == 1


def test_structured_exception_is_retained_in_attempt_and_failure_hook():
    from testpilot.core.hook_policy import HookDispatcher, HookPolicyConfig
    class SerialWrapCommandError(RuntimeError):
        def __init__(self, message, result):
            super().__init__(message)
            self.result = result
    evidence = {"error_code": "AUTOBOOT_QUIET", "retry_after_s": 4,
                "recommended_action": "wait", "non_replayable": False}
    seen = []
    hooks = HookDispatcher(HookPolicyConfig(enabled_hooks={"on_failure"}))
    hooks.register("on_failure", lambda ctx, payload: seen.append(dict(payload)))
    class Plugin:
        def setup_env(self, *a, **kw):
            return True
        verify_env = setup_env
        def execute_step(self, *a, **kw):
            raise SerialWrapCommandError("boot wait", evidence)
        def teardown(self, *a, **kw):
            pass
    result = ExecutionEngine({}, hooks).execute_with_retry(
        plugin=Plugin(), case={"id": "D001", "steps": [{"command": "probe"}]},
        runner={}, execution_policy={"retry": {"max_attempts": 1}})
    assert seen[0]["transport_result"] == evidence
    assert result.attempts[0]["transport_result"] == evidence
    assert result.abort_run is False
