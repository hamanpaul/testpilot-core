from __future__ import annotations

from pathlib import Path



def test_plugin_context_does_not_hold_private_agent_runtime() -> None:
    source = (Path(__file__).resolve().parents[1] / "src/testpilot/cli.py").read_text(
        encoding="utf-8"
    )

    assert 'ctx.obj["agent_runtime"]' not in source
    assert 'ctx.obj["provider_config"] = None' in source
