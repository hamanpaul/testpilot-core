## ADDED Requirements

### Requirement: Core 的迴圈是唯一的執行方式
沒有自己的 runner 時，orchestrator SHALL 用 core 的迴圈依序執行每個選到的 case：`setup_env`、`verify_env`、每個 step、`evaluate`、`teardown`，並保留每次嘗試的記錄。Core MUST NOT 有只列出 case 而不執行的路徑，也 MUST NOT 呼叫模型來選 runner、規劃或分析。

#### Scenario: 只有必要 hook 的 plugin
- **WHEN** 執行一個沒有 runner 也沒有 reporter 的 plugin
- **THEN** 每個 case 都執行，並產生結果與報表

### Requirement: Hook 的回傳值是精確的
`setup_env()`、`verify_env()` 與 `evaluate()` MUST 剛好回傳 `True` 或 `False`，step 的結果 MUST 是含有布林 `success` 的 mapping。其他值 SHALL 是 `FailConfig`，不重試。Plugin 沒有分類的 `False`，在環境階段 SHALL 是 `FailEnv`，在 step 與判定階段 SHALL 是 `FailTest`。例外的類型與文字 SHALL 出現在 comment。

#### Scenario: evaluate 忘記回傳
- **WHEN** `evaluate()` 回傳 `None`
- **THEN** case 是 `FailConfig`，comment 指出是哪個 hook，而且沒有重試

### Requirement: 結果無法確認時停止整個 run
Plugin SHALL 以 `raise OutcomeUnknown(...)`、`"outcome": "unknown"`，或 `transport_result` 裡指南列出的收據寫法，說明命令的結果無法確認。Core SHALL 記成 `FailEnv`、不重試、不 teardown，並停止整個 run。Core MUST NOT 從其他欄位的字詞猜測。

#### Scenario: 逾時的命令
- **WHEN** 一個 step 以 `OutcomeUnknown` 結束
- **THEN** 之後的 step、teardown 與 case 都不執行，exit code 為 3

#### Scenario: 成功與無法確認同時出現
- **WHEN** 一個 step 回傳 `success: True` 與 `outcome: "unknown"`
- **THEN** 結果是無法確認

### Requirement: 執行不修改 plugin 的檔案
Core 的執行路徑 MUST NOT 新增、改寫或重新命名 plugin 的 case 檔。

#### Scenario: 執行前後相同
- **WHEN** 執行任何 plugin
- **THEN** 它的 `cases/` 沒有變更

## MODIFIED Requirements

### Requirement: prepare_run 為唯讀 hook
`PluginBase` SHALL 提供 `prepare_run(case_ids) -> PreparedRun`，預設載入全部 case，依 `id` 與 `aliases` 選擇；不存在的名稱 SHALL 是用法錯誤。覆寫時 SHALL 先呼叫 `super().prepare_run(case_ids)`。`prepare_run` MUST NOT 修改 case 檔。

#### Scenario: 未覆寫 prepare_run 的 plugin
- **WHEN** 一個未覆寫 `prepare_run` 的 plugin 以 `--case` 執行
- **THEN** 只執行 `id` 或 `aliases` 完全相同的 case

#### Scenario: prepare_run 不寫 case 檔
- **WHEN** 任何 plugin 的 `prepare_run` 被呼叫
- **THEN** case 資料夾沒有任何檔案被新增、改寫或重新命名

## REMOVED Requirements

### Requirement: core 擁有預設 test-case run 迴圈
**Reason**: 原文規定了 `RunBackend`、韌體版本 hook、模型規劃與分析階段，以及特定 plugin 的路徑；2.0 都沒有。
**Migration**: 由「Core 的迴圈是唯一的執行方式」取代。

### Requirement: run 路徑不得修改 case YAML(alignment 唯讀)
**Reason**: 原文規定特定 plugin 的對齊與報表標記。
**Migration**: Core 的部分由「執行不修改 plugin 的檔案」取代；對齊由該 plugin 自己處理。
