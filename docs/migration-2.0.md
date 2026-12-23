# 從 SDK 1.x 遷移到 2.0

`testpilot-core` 1.0.0 提供 plugin SDK `2.0`。宣告 `api_version = "1.x"` 的 plugin 會被拒絕載入，訊息會指到這份文件。新的寫法見 [plugin 開發指南](plugin-dev-guide.md)；這裡只列差異。

## 1. 先決定：留在 1.x，還是遷移

| 選擇 | 要做的事 |
|---|---|
| 留在 1.x | Plugin 的 `dependencies` 維持 `testpilot-core<1.0`，環境也不更新到 1.0。1.x 與 2.0 的 plugin 不能裝在同一個環境 |
| 遷移 | 照第 3 節改 plugin，依賴改成 `testpilot-core>=1.0,<2.0`，再更新環境 |

## 2. 更新安裝

**從 0.3.x 到 1.0.0：取得這個 repository 新版的 `scripts/install.sh` 並執行。要執行新版的 `install.sh`，不是 `testpilot --update`**；0.3.x 的 `--update` 只會重裝原本的版本，或因為無法備份而停下。

```bash
bash scripts/install.sh
testpilot --verify-install
```

- 安裝程式建立全新的環境；新環境通過 `--verify-install` 之前，舊環境會保留，失敗時放回去。
- 預設的 `install-manifest.yaml` 不列 plugin。舊環境裡有、新環境沒有的 plugin 會讓安裝停下來，舊環境不變。自己寫一份 manifest，列出每個 plugin 支援 2.0 的版本，用 `TESTPILOT_MANIFEST=<檔案>` 執行。
- **Core 不再安裝 serialwrap。** 舊的安裝程式把它裝在 `~/.local/share/testpilot/.venv/bin/serialwrap`；更新後這個檔就沒有了，安裝時不會另外提醒。需要它的 plugin 要自己安裝 serialwrap，並設定 `SERIALWRAP_BIN` 或 `PATH`。
- 新的 skill 是 `~/.agents/skills/testpilot-plugin-authoring`。舊的 `~/.agents/skills/testpilot-normal-test` 不會被動到；不需要就自己刪除。

## 3. 改 plugin 的步驟

1. `api_version = "2.0"`，`dependencies` 改成 `testpilot-core>=1.0,<2.0`。
2. 依第 4 節換掉已移除的名稱。
3. 每個 hook 改成回傳指南第 4 節規定的值。最常見的錯誤是 `evaluate()` 回傳 `None`、mapping 或比對結果的物件。
4. 找出每個會逾時或被中斷的命令，改用 `raise OutcomeUnknown("…")` 或 `"outcome": "unknown"`（第 6 節）。
5. 自己的 runner 改成 `run(context)`（第 6 節）。
6. 報表先用 core 的預設；不夠再加 template。
7. 在沒有硬體的情況下，用一個通過、一個失敗、一個逾時的 case 各跑一次，再到實機上驗證。

## 4. 已移除的公開名稱

`testpilot.api` 少了 22 個名稱：

| 名稱 | 改用 |
|---|---|
| `TransportBase` | 沒有基底類別。Plugin 直接呼叫板子工具；共用程式放在 plugin 的 package <!-- doc-drift-ignore --> |
| `StubTransport` | 測試裡用自己的替身函式，例如 `lambda command: "ok"` <!-- doc-drift-ignore --> |
| `create_transport` | Plugin 自己讀 testbed，自己建立連線 <!-- doc-drift-ignore --> |
| `resolve_serialwrap_binary` | `os.environ.get("SERIALWRAP_BIN") or shutil.which("serialwrap")`；用法看 serialwrap 自己的 skill <!-- doc-drift-ignore --> |
| `RunBackend` | 沒有。需要整個 run 的準備或收尾時，寫自己的 runner（指南第 11 節） <!-- doc-drift-ignore --> |
| `RunHandle` | 同上；run 的資料在 `RunContext` <!-- doc-drift-ignore --> |
| `ExportRequest` | Core 不匯出 console log。Plugin 把 log 存到 `case["_artifact_dir"]` <!-- doc-drift-ignore --> |
| `ExportResult` | 同上 <!-- doc-drift-ignore --> |
| `RunCapability` | 沒有。在 `bind_testbed_config()` 或 `verify_env()` 檢查需要的能力 <!-- doc-drift-ignore --> |
| `PrepareRunAfterCaptureContext` | 沒有開跑前的 gate。在自己的 runner 開頭檢查，不合格就 `context.stop("原因")` <!-- doc-drift-ignore --> |
| `PrepareRunGateEvidence` | 同上；證據寫進 `context.artifact_dir` <!-- doc-drift-ignore --> |
| `PrepareRunGateOutcome` | 同上 <!-- doc-drift-ignore --> |
| `PrepareRunGateResult` | 同上 <!-- doc-drift-ignore --> |
| `CaptureRolePlanRequest` | 沒有。用 `topology.get_device("名稱")` 讀需要的裝置 <!-- doc-drift-ignore --> |
| `RolePlanOptionRequest` | 同上 <!-- doc-drift-ignore --> |
| `RolePlanIdentity` | 同上 <!-- doc-drift-ignore --> |
| `RolePlanProviderOption` | 同上 <!-- doc-drift-ignore --> |
| `EffectiveRolePlan` | 同上；要留在記錄裡的值列在 `testbed_report_keys` <!-- doc-drift-ignore --> |
| `case_band_results` | 每個頻段寫成一個 case，或在 plugin 的 `evaluate()` 與 `report_fields()` 處理 <!-- doc-drift-ignore --> |
| `overall_case_status` | `evaluate()` 回傳的單一 `True`／`False` <!-- doc-drift-ignore --> |
| `case_d_number` | 在 case 檔加 `aliases`，或在自己的 `prepare_run()` 轉換；轉換不出來要丟出例外 <!-- doc-drift-ignore --> |
| `excel_adapter` | Plugin 自己依賴 `openpyxl`，用 `create_reporter()` 產生檔案 |

## 5. 已移除的成員、參數與設定

| 項目 | 改用 |
|---|---|
| `PluginBase.required_run_capabilities`、`capture_role_plan_request`、`prepare_run_after_capture()` | 第 4 節相同名稱的說明 |
| `PluginBase.report_formats` | 沒有。格式由 template 的副檔名或 `create_reporter()` 決定 <!-- doc-drift-ignore --> |
| `PreparedRun.run_start_gate`、`PreparedRun.effective_role_plan` | 沒有。`no_io` 還在，但沒有作用 |
| Core 自動呼叫的 `capture_dut_firmware_version()` | Plugin 自己讀版本，用 `report_fields(None)` 放進報表 |
| `--dut-fw-ver`；`run_plugin_cases(…, dut_fw_ver)` 的參數 | 同上；需要手動輸入就放進 testbed |
| `run_plugin_cases()` 執行完會返回 | 不再返回，直接用 run 的 exit code 結束指令。寫在它後面的程式要搬走 |
| `MarkdownReporter`、`JsonReporter`、`HtmlReporter`、`generate_reports()` 的頻段欄位與頻段統計 | 名稱還在，但只依每列的 `result`（`Pass`／`Fail`）或 `diagnostic_status` 計數。只有 `result_5g` 這類欄位的失敗會算進 `other_cases`，不算進 `failed_cases`；每列要自己填 `result` |
| Reporter 收到的 `run_result` 的 `fw_ver`、`fw_ver_source`、`dut_log_path`、`sta_log_path`、`timing_rows`、`agent_trace_count`、`run_started_monotonic`、`run_started_at_iso`、`first_case_started_monotonic`、`first_case_started_at_iso`、`version_manifest`，以及每個 case 的 `source_row`、`seq_start`、`seq_end`、`drift`、`dut_log_lines`、`sta_log_lines` | 沒有。剩下的欄位見指南第 13 節；韌體版本與 log 路徑由 plugin 自己交給自己的 reporter <!-- doc-drift-ignore --> |
| `run_one_case(…, run_backend=…)` | 用替身 plugin 或替身工具測試 |
| `testpilot.transport`、`testpilot.runtime` | 不存在 |
| `COPILOT_PROVIDER_*`、`COPILOT_MODEL` 環境變數，Copilot SDK 與 Azure 登入 | 沒有。需要 agent 修環境時用 `request_takeover()`（指南第 14 節） |
| `agent-config.yaml` 的 `runners` 與模型優先序 | 不再讀取。`execution`、`hooks`、`remediation` 還在 |
| `build_tier2_remediation_context()`、`execute_tier2_remediation()` | 名稱還在，但已棄用、不會被呼叫。改用 `request_takeover()` |
| 執行期附帶的 `rich`、`openpyxl` 等套件 | Plugin 用到就自己宣告。Core 只依賴 `click` 與 `pyyaml` |

## 6. 行為改變

| 1.x | 2.0 |
|---|---|
| Hook 的回傳值當成真假值 | `setup_env()`、`verify_env()`、`evaluate()` 必須剛好回傳 `True`／`False`；step 的 `success` 也是。其他值是 `FailConfig`、不重試 |
| 沒有分類的失敗是 `Inconclusive` | 依階段：環境 → `FailEnv`，step 與判定 → `FailTest`。`Inconclusive` 留給例外 |
| Core 從 step 結果的各種欄位猜測命令是否完成 | 只看 plugin 明確說出來的：`"outcome": "unknown"` 或 `raise OutcomeUnknown(…)`。放在 `transport_result` 的收據只認得指南第 5 節列出的寫法；寫在 `captured` 等自己的欄位裡不算 |
| 工具回報 `pending_human`（等待人處理） | Core 不認識這個字。Plugin 要當成無法確認的結果處理 |
| 自己的 runner 是 `run(orchestrator, plugin_name, case_ids, dut_fw_ver, provider_config)`，回傳值就是結果 | `run(context)`；回傳值忽略。用 `context.run_case()` 或 `context.record()` 留下結果 |
| 沒有 reporter 時不執行任何 case | 一律執行，並產生 `report.md` |
| Exit code 幾乎都是 0 | 0、1、2、3、130（指南第 12 節）。呼叫 testpilot 的 script 與 CI 要跟著改 |
| 壞掉的 case 檔略過 | 整批拒絕，並列出每個檔的問題 |
| `--case` 不存在時不執行任何 case | 錯誤，exit code 2 |
| `--case D017` 會比對 id 裡的編號 | 只比對完整的 id 與 `aliases` |
| Case 必須有 `topology`，step 必須有 `action` 與 `target` | `topology` 選填；step 有 `id`，以及 `command` 或 `action` |
| 沒有 `testbed.yaml.example` 就不能執行 | 選配。沒有標記的 `configs/testbed.yaml` 會改名為 `testbed.yaml.bak`，不再直接蓋掉 |
| 結果在 plugin 自訂的位置與格式 | 每個 run 都有 `run.json` 與 `results.jsonl`；讀取舊 JSON 報表的程式要改 |

## 7. Agent 接手取代 tier-2 計畫

1.x 的 core 問模型一次、拿到 JSON 計畫，再交給 plugin 執行。2.0 由 core 在沙箱裡啟動 CLI agent，agent 直接呼叫 plugin 提供的工具。搬移方式：

1. `build_tier2_remediation_context()` 裡列出的每個 capability，改成一個 `AgentTool`，參數檢查留在工具裡。
2. `execute_tier2_remediation()` 的執行程式搬進工具的函式。
3. 覆寫 `request_takeover()` 回傳 `TakeoverRequest`，時間與呼叫次數上限由 plugin 給。
4. `verify_env()` 不變；它仍是環境修好的唯一證明。
5. 刪除兩個 tier-2 hook，以及 `agent-config.yaml` 的 `remediation.tier2`。

Tier-1（兩次嘗試之間的固定修復）照舊。
