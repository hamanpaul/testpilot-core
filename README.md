# TestPilot

> `testpilot-core` runs tests that plugins define. It selects cases, runs them in order, retries, keeps the evidence and writes the report. The plugin owns the test: what to do with the target, how to judge the result and how to clean up. Core knows no board, no protocol and no product.

TestPilot Core 是以 plugin 擴充的測試執行框架。Plugin 決定怎麼操作待測目標、怎麼判定、怎麼清理；core 負責選 case、依序執行、重試、保存證據、產生報表與重複執行。Core 不認識任何板子、通訊方式或產品，也不改變 plugin 的判定。

安裝後約 4 MB，執行期只依賴 `click` 與 `pyyaml`。需要 Python 3.11 以上。

> 從 0.3.x 或 SDK 1.x 升級，先看[遷移指南](docs/migration-2.0.md)。

## Install

**只要 core，或要開發 plugin：** 從 GitHub Release 下載 wheel，裝進自己的環境。

```bash
python3 -m venv .venv
.venv/bin/pip install testpilot_core-<version>-py3-none-any.whl
```

**受管理的安裝：** 在這個 repository 的 checkout 執行，需要 `gh`。

```bash
bash scripts/install.sh
```

| 位置 | 內容 |
|---|---|
| `~/.local/share/testpilot/.venv` | 執行環境 |
| `~/.local/bin/testpilot` | 指令，不必 activate |
| `~/.agents/skills/testpilot-plugin-authoring` | 給 agent 的 plugin 撰寫 skill |

- 預設的 `install-manifest.yaml` 只有 core。要一起裝 plugin，就複製它、在 `plugins:` 列出來，用 `TESTPILOT_MANIFEST=<檔案>` 執行；`--plugins <名稱>` 只裝其中幾個。manifest 要寫成一行一個欄位，`plugins:` 是清單；看不懂的寫法會停下來。非公開的 plugin repository 用 `TESTPILOT_INSTALL_TOKEN` 提供唯讀 token。
- 每次都建立全新的環境；通過 `--verify-install` 才換掉舊的，任何一步失敗都會放回去。Core 與 plugin 的依賴一起解析，不相容就不安裝。
- 之後更新用 `testpilot --update`；加上 `<ref>` 就改用該 git ref 的 manifest。用自己的 manifest 安裝的，更新時也要給：`TESTPILOT_MANIFEST=<檔案> testpilot --update`。
- 沒有網路的機器：在有網路、架構與 Python 版本相同的 Linux 執行 `bash scripts/build-bundle.sh`，把產生的 `.tar.gz` 與 `.tar.gz.SHA256SUMS` 一起帶過去，執行 `bash scripts/install.sh --offline <bundle>.tar.gz`。

## Usage

```bash
testpilot list-plugins
testpilot list-cases <plugin>
testpilot run <plugin> --case <case-id>
testpilot run <plugin> --repeat 20 --stop-on-fail
testpilot run <plugin> --duration 12h
testpilot ./my_plugin
```

最後一種是路徑模式：指向有 `pyproject.toml` 的 plugin 專案，不必安裝，選項相同。

結果在目前資料夾（或 `--root`）的 `plugins/<plugin>/reports/<run_id>/`：`report.md`、`run.json`、`results.jsonl`，以及每個 case 的記錄。`run.json` 也記下 core、plugin 與 case 的 hash 及 git 狀態，正式測試前請先 commit。

| Exit code | 意義 |
|---|---|
| 0 | 全部通過 |
| 1 | 有 case 失敗 |
| 2 | 用法錯誤，或 testbed 檔讀不出來 |
| 3 | 沒有完整結果：停止、出錯，或有 case 沒跑 |
| 130 | 被中斷 |

### 指令說明

<!-- testpilot-help:start -->
<!-- BEGIN: cli-help marker="testpilot-help" -->
Usage: testpilot [OPTIONS] COMMAND [ARGS]...

  TestPilot — plugin-based test automation and verification framework.

  A plugin can be selected two ways:
    testpilot <PLUGIN_NAME> [ARGS]...  registry mode — an installed plugin
                                       that registers a command of its own;
                                       'testpilot run <PLUGIN_NAME>' works
                                       for every installed plugin
    testpilot <PLUGIN_PATH> [ARGS]...  path mode — a plugin project directory
                                       (the one holding pyproject.toml with a
                                       testpilot.plugins entry point); runs
                                       without installing it, e.g.
                                       testpilot /path/to/plugin

  Both forms dispatch to the same plugin-owned command, so plugin options
  apply identically. PLUGIN_PATH may be absolute or relative; a registered
  command always takes precedence over a same-named directory.

  To write a plugin, read the file that 'testpilot skill' names.

Options:
  --version         Show version and exit.
  -v, --verbose     Enable debug logging.
  --root DIRECTORY  Project root directory.
  --update REF      Install what install-manifest.yaml names at the git REF
                    (default: main), then exit.
  --verify-install  Report managed install health and exit.
  --help            Show this message and exit.

Commands:
  agent-check     Try an agent CLI once in the sandbox, with your own login.
  install-doctor  Check manifest plugin API-compat against installed core...
  list-cases      List test cases for a plugin.
  list-plugins    List available test plugins.
  run             Run tests for a plugin.
  skill           Print the path of the guide for writing a plugin.
<!-- END: cli-help marker="testpilot-help" -->
<!-- testpilot-help:end -->

<!-- testpilot-update-help:start -->
<!-- BEGIN: cli-help marker="testpilot-update-help" -->
Usage: testpilot [OPTIONS] COMMAND [ARGS]...

  TestPilot — plugin-based test automation and verification framework.

  A plugin can be selected two ways:
    testpilot <PLUGIN_NAME> [ARGS]...  registry mode — an installed plugin
                                       that registers a command of its own;
                                       'testpilot run <PLUGIN_NAME>' works
                                       for every installed plugin
    testpilot <PLUGIN_PATH> [ARGS]...  path mode — a plugin project directory
                                       (the one holding pyproject.toml with a
                                       testpilot.plugins entry point); runs
                                       without installing it, e.g.
                                       testpilot /path/to/plugin

  Both forms dispatch to the same plugin-owned command, so plugin options
  apply identically. PLUGIN_PATH may be absolute or relative; a registered
  command always takes precedence over a same-named directory.

  To write a plugin, read the file that 'testpilot skill' names.

Options:
  --version         Show version and exit.
  -v, --verbose     Enable debug logging.
  --root DIRECTORY  Project root directory.
  --update REF      Install what install-manifest.yaml names at the git REF
                    (default: main), then exit.
  --verify-install  Report managed install health and exit.
  --help            Show this message and exit.

Commands:
  agent-check     Try an agent CLI once in the sandbox, with your own login.
  install-doctor  Check manifest plugin API-compat against installed core...
  list-cases      List test cases for a plugin.
  list-plugins    List available test plugins.
  run             Run tests for a plugin.
  skill           Print the path of the guide for writing a plugin.
<!-- END: cli-help marker="testpilot-update-help" -->
<!-- testpilot-update-help:end -->

### 讓 agent 修復環境（選配，預設關閉）

環境準備失敗時，plugin 可以請 core 在沙箱裡啟動一個 CLI agent（`claude`、`codex`、`copilot`、`pi`、`gemini`、`grok` 或 `agy`）。Agent 只能用 plugin 提供的工具，看不到裝置、測試檔與 testpilot 本身；判定仍由 plugin 的 `verify_env()` 與 `evaluate()` 決定。需要 Linux 與 `bwrap`。

```bash
testpilot agent-check claude
```

這會用你自己的登入，在沙箱裡做一次很小的呼叫。通過後，它會印出要放進 `~/.config/testpilot/agents.yaml` 的內容；放進去才算啟用，而且只對那個版本、模型與 effort 有效。Core 不會更新登入；剩餘時效不到時間上限加 5 分鐘時，不啟動 agent。每次接手都留下 `agent_takeover/<case>.json`，它保存 CLI 送出的內容，分享前先看過。

## 寫 plugin

```bash
testpilot skill
```

這會印出隨 wheel 安裝的 `SKILL.md` 的路徑。旁邊有範本、報表 template 與指南，只裝了 wheel 也夠用。在 repository 裡是同一份內容，但沒有 `references/`；`SKILL.md` 連到的兩份指南在 `docs/`：

- [SKILL.md](skills/testpilot-plugin-authoring/SKILL.md)：決策與必守規則
- [Plugin 開發指南](docs/plugin-dev-guide.md)：每個 hook、報表、重複執行與 agent 接手，附可執行的範例
- [遷移指南](docs/migration-2.0.md)：SDK 1.x → 2.0
- [`examples/sample_echo`](examples/sample_echo/README.md)：不需要硬體的完整 plugin

## 其他文件

- [系統規格](docs/spec.md)、[private hook projection](docs/private-hook-projection.md)、[版本與發佈流程](docs/release-flow.md)
- [架構圖](docs/architecture/architecture.html)與[來源事實](docs/architecture/facts.json)仍是 2.0 之前的設計，之後另外更新。
- `docs/audit-guide.md`、`docs/enhance-plan-v1.md`、`docs/test-plan.md`、`docs/phases/` 與 `docs/superpowers/` 是歷史紀錄，描述的是 2.0 之前的系統。

## 開發

```bash
uv sync --extra dev --locked
.venv/bin/python -m pytest -q tests
```

使用者看得到的改動，在 `changelog.d/` 加一個檔。流程見[版本與發佈流程](docs/release-flow.md)。

## Version

版本寫在 `VERSION`，release tag 是 `vX.Y.Z`。Plugin SDK 的版本是另一個號碼：`testpilot.api.API_VERSION`，目前是 `2.0`。`testpilot --version` 列出 core、每個已安裝的 plugin，以及它們宣告的 SDK 版本。
