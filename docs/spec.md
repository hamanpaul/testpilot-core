# TestPilot 系統規格

這份文件說明 `testpilot-core` 內部怎麼分工，給修改 core 的人看。Plugin 作者要的規則在[開發指南](plugin-dev-guide.md)，這裡不重複。每項能力的正式需求在 `openspec/specs/`。

## 1. 三條界線

1. **Core 不認識領域。** 原始碼、wheel 與 template 裡沒有板子、通訊方式、產品或 plugin 的名稱；只有遷移指南例外。操作待測目標的是 plugin。
2. **判定屬於 plugin。** Core 不把失敗變成通過，也不把通過變成失敗；template 只能顯示結果。
3. **結果無法確認時不是成功。** 不重送、不重試、不 teardown，整個 run 停止。

## 2. 模組

```text
src/testpilot/
  api/          公開的 plugin SDK。只有這裡的名稱有相容承諾
  cli.py        指令、安裝檢查與 --update
  core/
    plugin_loader.py, plugin_project.py   已安裝的 plugin 與路徑模式
    plugin_base.py                        plugin 的基底類別
    orchestrator.py, repeat.py            一次執行，以及它的每一輪
    run_loop.py, run_context.py           core 的迴圈；plugin 自己的 runner 也用同一個 context
    execution_engine.py                   一個 case 的嘗試、重試與記錄
    results.py                            step 與命令結果的唯一解讀處
    remediation.py                        兩次嘗試之間的自動修復
    provenance.py                         這次執行的是哪一份 core、plugin 與 case
    testbed_*.py                          testbed 的準備與讀取
  reporting/    結果列、template 與預設報表
  schema/       case 檔的檢查
  takeover/     agent 接手：沙箱、工具伺服器、對外連線的限制與 CLI 設定
  install/      manifest 與 SDK 相容性檢查
```

`core/tier2_recovery.py`、`core/advisory.py`、`core/usage_ledger.py`、`core/assistance_metrics.py`、`reporting/usage_reporter.py` 與 1.x 的 reporter 只為了相容性與既有測試保留，不要在上面加東西。

## 3. 一次執行

```text
CLI ─ 載入 plugin（檢查 api_version）─ 準備 testbed ─ 每一輪：
  prepare_run ─ 選 case ─ 建立 run 資料夾與 run.json
    每個 case：最多 max_attempts 次
      setup_env → verify_env → execute_step × N → evaluate → teardown
      每個 case 結束就寫一列 results.jsonl
  報表 ─ run.json 的最後狀態 ─ exit code
```

- Core 的迴圈與 plugin 自己的 runner 走同一個 `RunContext`，所以記錄、停止與報表的規則只有一份。
- `results.jsonl` 的一列由 `CaseRunRecord.row()` 產生；報表與 console 都讀這一列。
- 執行中斷也會留下已完成的列，沒跑的 case 列在 `run.json` 的 `unfinished_case_ids`。
- 結果詞彙、失敗類型與 exit code 見指南第 4、5、12 節。

## 4. Agent 接手

預設關閉，只在操作者啟用、plugin 要求、而且是最後一次嘗試的環境失敗時執行。

- Agent 在 `bwrap` 沙箱裡，看不到裝置、測試檔與 testpilot。沙箱先自我檢查，任何一項不符合就不啟動 agent。
- 工具在沙箱外由 plugin 的程式執行，一次一個，次數由 core 計算。
- 對外只能連到該 CLI 列出的主機。這些主機收到什麼資料，core 看不到。
- Agent 說什麼都不算結果。所有程序與工具都停下來之後，core 才呼叫 `verify_env()`，只有 `True` 才繼續同一次嘗試。

操作方式與結束原因見指南第 14 節。

## 5. 相依與大小

執行期只有 `click` 與 `pyyaml`。CI 用 `scripts/check_installed_size.py` 檢查安裝後的大小與相依清單。

## 6. 不做的事

- Transport、板子連線、韌體、頻段或任何產品的知識
- 平行執行 case、資料庫、template 引擎
- 沒有沙箱的 agent 模式，或讓 agent 決定判定
