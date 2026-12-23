import pathlib
import sys

import pytest

_SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run a plugin object through core, exactly as ``testpilot run`` does."""
    from testpilot.core.orchestrator import Orchestrator
    from testpilot.core.plugin_loader import PluginLoader

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))  # no agent of the operator

    def start(plugin, **options):
        PluginLoader.register_override(plugin.name, plugin)
        try:
            result = Orchestrator(project_root=tmp_path).run(plugin.name, **options)
        finally:
            PluginLoader.clear_overrides()
        return {**result, "folder": pathlib.Path(result["artifact_dir"])}

    return start
