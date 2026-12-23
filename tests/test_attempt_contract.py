"""What one attempt makes of the answers of a plugin."""

from __future__ import annotations

from tests.demo import case, make_plugin, only_run, run, stored


def _without_comment(_self, _hook, payload):
    if "comment" in payload["data"]:
        payload["data"]["comment"] = ""
    return payload


def test_a_failed_step_is_never_a_pass_even_without_a_comment(tmp_path):
    plugin = make_plugin(
        tmp_path, [case("A")], execute_step={"success": False, "output": "no answer"},
        project_hook_payload=_without_comment,
    )
    result = run(plugin, tmp_path)
    assert result["overall"] == "FAIL"
    assert "evaluate:A" not in plugin.calls
    assert stored(only_run(tmp_path))[1][0]["result"] == "Fail"
