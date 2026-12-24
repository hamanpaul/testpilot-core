---
name: testpilot-plugin-authoring
description: Use when writing, reviewing or migrating a TestPilot plugin for testpilot-core (SDK 2.0) - from the packaged template to a plugin that runs, including exact hook return values, failure types, unconfirmed command outcomes, reports, repeated runs and agent take-over. Works with only the wheel installed.
---

# 撰寫 TestPilot plugin

這裡只有決策與必守規則。欄位、參數與可執行的完整範例在同一資料夾的 [references/plugin-dev-guide.md](references/plugin-dev-guide.md)；SDK 1.x 的 plugin 先看 [references/migration-2.0.md](references/migration-2.0.md)。

## 1. 什麼時候用

- 要寫新的 plugin、檢查現有的 plugin，或把 1.x 的 plugin 移到 SDK `2.0`。
- 只是要執行已安裝的 plugin 時不需要這份 skill：`testpilot list-plugins`、`testpilot list-cases <plugin>`、`testpilot run <plugin>`。

不要拿其他 plugin 當範本；它們可能是照舊的 SDK 寫的。從這裡的範本開始。

## 2. 誰負責什麼

- **Plugin**：case、怎麼操作待測目標、怎麼判定、失敗類型、清理、agent 可用的工具與限制。
- **Core**：選 case、依序執行、重試、記錄、報表、重複執行、exit code。它不認識任何板子，也不改判定。

Plugin 只從 `testpilot.api` import。

## 3. 從範本開始

沒有 `init` 指令。

```bash
cp -r "$(dirname "$(testpilot skill)")/assets/plugin-template" my_plugin
testpilot ./my_plugin
```

範本本身會以 `FailConfig` 結束，因為它還沒有操作任何目標；這是正常的起點。接著改：

1. `pyproject.toml`：專案名稱、entry point，以及 `packages`（package 資料夾的名稱；漏改時 wheel 裡沒有程式）；保留 `testpilot-core>=1.0,<2.0`。
2. `plugin.py`：`name` 等於 entry point 的名稱，`api_version = "2.0"`，寫 `execute_step()` 與 `evaluate()`。
3. `cases/*.yaml`：每個檔一個 case。
4. 每台環境不同的值放進 `testbed.yaml.example`，不要寫死。

路徑模式（`testpilot ./my_plugin`）不必安裝。managed 環境沒有 pip；要安裝就自己建 venv，裝 core 的 wheel 與這個 plugin。

## 4. Core 的迴圈，或自己的 runner

用 core 的迴圈，除非 case 之間要共用準備、順序在執行中才能決定，或 case 不能拆成 step。這時才覆寫 `create_runner()`，並用 `context.run_case(case)` 執行每個 case，case 要原樣傳入。`context.record(...)` 沒有重試與契約檢查，是最後手段。

## 5. 每個階段回傳什麼

| Hook | 回傳 |
|---|---|
| `setup_env`、`verify_env`、`evaluate` | 剛好是 `True` 或 `False`；失敗時 `return fail(...)` |
| `execute_step` | `{"success": True 或 False, "output": "…"}` |
| `teardown` | `None`；清理沒有成功時 `{"status": "failed", "reason_code": "…", "comment": "…"}` |

其他任何值都是 `FailConfig`，不重試。不要用型別轉換湊出布林值，那會讓字串 `"false"` 變成通過。

## 6. 選擇失敗類型

| 類型 | 什麼時候用 |
|---|---|
| `FailTest` | 待測目標做錯了 |
| `FailEnv` | 環境不能用 |
| `FailConfig` | case、testbed 或 plugin 設定錯了 |
| `Inconclusive` | 不能歸類，需要人看 |

用 `fail(case, "FailEnv", "原因")` 說清楚。環境問題放在 `setup_env()`／`verify_env()`，不要等到 `evaluate()` 才變成 `FailTest`。繼續下去沒有意義時加 `abort_run=True`。例外與原因的文字會原樣進入報表，不要放密碼。

## 7. 無法確認的結果，絕不是成功

命令逾時、被中斷或連線斷掉，而且可能已經改變待測目標時：

```python
raise OutcomeUnknown("reboot: no answer in 30 s")
```

- Core 不重試、不清理，並停止整個 run（exit code 3）。
- Return code 0 不夠：工具若說「中斷後救回」「只收到一部分」「已接受但未確認」，也要這樣宣告。Core 看不到 plugin 沒說的事。
- 每次呼叫工具都要有時間上限，用 `step["timeout"]`；core 不會中斷超時的 step。
- 只有確定重做也沒有影響的讀取命令，逾時才可以當作普通失敗：`{"success": False}`。Core 會再試一次，第二次成功就是 `Pass`；沒有回應本身就是要抓的問題時，在 `agent-config.yaml` 把 `max_attempts` 設成 `1`。

## 8. 判定條件放在 YAML

期望的文字、門檻與次數寫在 case 檔的 `pass_criteria` 或自己的欄位，用 `validate_case()` 檢查。測試期間改了條件或程式，就重跑全部受影響的 case，不能沿用舊結果。

## 9. 正式測試前先 commit

`run.json` 記著 core、plugin 與 case 的 hash 以及 git 狀態。沒有 commit 時仍可執行，但結果無法對回一個版本。確認 `provenance.source_fixed` 是 `true`；`pip install ./my_plugin` 看不出 commit，一律是 `false`。

## 10. 重複執行用 core 的選項

```bash
testpilot ./my_plugin --repeat 20
testpilot ./my_plugin --duration 12h --stop-on-fail
```

不要另外寫外層迴圈。Exit code：0 全部通過，1 有 case 失敗，2 用法錯誤，3 沒有完整結果，130 被中斷。

## 11. 報表：先用預設，再換 template

1. 什麼都不寫，core 就產生 `report.md` 表格。
2. 需要自己的版面或欄位時，複製 `assets/report-template.md`，用 `report_template()` 指過去，用 `report_fields(row)` 提供 `{{plugin.<名稱>}}`。`{{status}}` 必須出現在區塊以外。
3. 只有非文字格式或多個檔案時，才寫 `create_reporter()`。

## 12. 板子工具有自己的 skill

Core 沒有通訊層；plugin 直接呼叫工具。工具的指令、狀態與復原方式看**該工具自己的 skill**，不要抄進 plugin 的文件，也不要憑記憶猜。原始 log 存到 `case["_artifact_dir"]`。

環境壞掉時想讓 agent 修復，覆寫 `request_takeover()`。工具、參數檢查與限制都由 plugin 負責；core 只在 `verify_env()` 再次回傳 `True` 後才繼續。

## 13. 完成前檢查

- [ ] 至少一個 case 會通過，也試過一個一定失敗的 case：結果是 Fail，exit code 是 1。
- [ ] 讓工具只在第一次逾時：結果是你要的那一種，不是重試後意外的 Pass。
- [ ] 拿掉一項環境條件：結果是 `FailEnv`，原因看得懂。
- [ ] `setup_env()` 改過的東西，`teardown()` 都還原；還原失敗會回報。
- [ ] 每個 hook 只回傳第 5 節的值，沒有型別轉換。
- [ ] 沒有寫死的位址、帳號或密碼；密碼不在例外文字、報表欄位或 `testbed_report_keys`。
- [ ] `--repeat 2` 可以跑，報表每輪一列。
- [ ] 換過 template 的話，用一個失敗的 case 看過報表。
- [ ] 已 commit，`source_fixed` 是 `true`。
