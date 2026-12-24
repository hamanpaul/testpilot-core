# run-repeat Specification

## Purpose

定義怎麼重複執行同一組 case、何時停止、總表的內容，以及指令的 exit code。

## Requirements

### Requirement: 重複執行由 core 控制
`testpilot run <plugin>` 與路徑模式 SHALL 接受 `--repeat N`、`--duration T` 與 `--stop-on-fail`。每一輪 SHALL 是獨立的 run，有自己的 `run_id` 與資料夾。兩個上限都給時 SHALL 以先到的為準；到時間後 MUST NOT 開始新的一輪，進行中的一輪 SHALL 做完。

#### Scenario: 固定輪數
- **WHEN** 以 `--repeat 3` 執行，而且某一輪有環境失敗
- **THEN** 仍然執行三輪

#### Scenario: 遇到測試失敗就停
- **WHEN** 以 `--repeat 20 --stop-on-fail` 執行，第二輪有 `FailTest`
- **THEN** 第二輪之後不再開始新的一輪

#### Scenario: 停止條件終止全部輪次
- **WHEN** 任一輪因結果無法確認、清理失敗或 plugin 要求而停止
- **THEN** 不再開始下一輪，exit code 為 3

### Requirement: 重複執行產生一份總表
執行超過一輪時 core SHALL 在 `repeat-<第一輪的 run_id>/` 寫入 `summary.json`、`results.jsonl` 與報表，列出每輪每個 case 的結果。

#### Scenario: 看出不穩定的 case
- **WHEN** 同一個 case 在三輪中通過兩次
- **THEN** 總表有三列，並標出輪次

### Requirement: Exit code 反映結果
執行指令 SHALL 以 0（每個選到的 case 都通過）、1（有 case 失敗）、2（用法錯誤）、3（沒有完整結果）或 130（被使用者中斷）結束。

#### Scenario: 有 case 沒跑
- **WHEN** run 停止時還有選到的 case 沒有結果
- **THEN** 整體結果不是 PASS，exit code 為 3
