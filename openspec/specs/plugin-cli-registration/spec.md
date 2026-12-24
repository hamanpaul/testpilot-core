# plugin-cli-registration Specification

## Purpose
Define how plugins register Click-based CLI commands without requiring the root
`testpilot` CLI module to know plugin names or import plugin internals.

## Requirements

### Requirement: plugin 經 register_cli 掛 CLI,cli.py 對 plugin 零具名
plugin SHALL 透過 `PluginBase.register_cli(self, registrar)` 註冊其 CLI 命令或群組；`registrar` 為 `CliRegistrar`（提供 `add_command`、`add_group`）。`src/testpilot/cli.py` MUST NOT 具名任何特定 plugin，亦 MUST NOT import plugin 內部模組。Plugin 需要的 helper SHALL 由 `testpilot.api` 匯出。

#### Scenario: cli.py 不含 plugin 具名
- **WHEN** 檢查 `src/testpilot/cli.py`
- **THEN** 沒有任何 plugin 的名稱

#### Scenario: plugin CLI 經 testpilot.api 接入
- **WHEN** 檢視 plugin 的 `register_cli`
- **THEN** 只 import `testpilot.api` 的名稱

### Requirement: CLI 啟動 eager 註冊且失敗隔離
`testpilot` CLI 啟動時 SHALL 載入所有已安裝的 plugin 並呼叫其 `register_cli`。任一 plugin 載入或註冊失敗 SHALL 被隔離：該 plugin 被跳過、於 stderr 印出警告（plugin 名與原因），其餘 plugin 與 core 命令 MUST 照常可用。

#### Scenario: 壞 plugin 不 brick CLI
- **WHEN** 某 plugin 的 register_cli 或載入拋出例外
- **THEN** `testpilot --help` 仍成功列出 core 與其他正常 plugin 命令；stderr 有該 plugin 被跳過的警告

#### Scenario: 正常 plugin 命令出現
- **WHEN** 已安裝的 plugin 註冊了指令，並執行 `testpilot --help`
- **THEN** 列出該指令

### Requirement: 沒有註冊指令的 plugin 也能執行
每個已安裝的 plugin SHALL 可用 `testpilot run <plugin>` 執行，不需要覆寫 `register_cli()`。

#### Scenario: 沒有自己指令的 plugin
- **WHEN** 對沒有覆寫 `register_cli()` 的 plugin 執行 `testpilot run <plugin> --repeat 2`
- **THEN** 執行兩輪，並產生總表
