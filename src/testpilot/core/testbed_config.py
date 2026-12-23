"""Testbed config — parse testbed.yaml and provide device/variable lookup."""

from __future__ import annotations

import io
import logging
import re
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)


class TestbedConfig:
    """解析 testbed.yaml，提供裝置設定與變數替換。"""
    __test__ = False

    def __init__(self, config_path: Path | str | None) -> None:
        self.path = None if config_path is None else Path(config_path)
        self.source_text: str | None = None
        self._raw: dict[str, Any] = {}
        self._data: dict[str, Any] = {}
        self._variables: dict[str, str] = {}
        self.load()

    def load(self) -> None:
        if self.path is None:  # the plugin has no testbed
            return
        if not self.path.exists():
            log.debug("testbed config not found: %s", self.path)  # run.json records which file was used
            return
        self.source_text = self.path.read_text(encoding="utf-8")
        raw = yaml.safe_load(io.StringIO(self.source_text))  # from a stream, so an error quotes no line
        self._raw = raw if isinstance(raw, dict) else {}
        self._data = self._raw.get("testbed", self._raw)
        self._variables = {
            k: str(v) for k, v in self._data.get("variables", {}).items()
        }

    @property
    def raw(self) -> dict[str, Any]:
        """Return the full parsed YAML dict (before testbed extraction)."""
        return self._raw

    @property
    def name(self) -> str:
        return self._data.get("name", "unnamed")

    @property
    def devices(self) -> dict[str, Any]:
        return self._data.get("devices", {})

    @property
    def variables(self) -> dict[str, str]:
        return dict(self._variables)

    def get_device(self, role: str) -> dict[str, Any]:
        """依角色名稱取得裝置設定。"""
        dev = self.devices.get(role)
        if dev is None:
            raise KeyError(f"device not found: {role}")
        return dev

    def resolve(self, text: str) -> str:
        """替換 {{VAR}} 為 variables 中的值。"""
        def _repl(m: re.Match) -> str:
            key = m.group(1).strip()
            if key in self._variables:
                return self._variables[key]
            log.warning("unresolved variable: {{%s}}", key)
            return m.group(0)
        return re.sub(r"\{\{(.+?)\}\}", _repl, text)
