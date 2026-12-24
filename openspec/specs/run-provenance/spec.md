# run-provenance Specification

## Purpose

定義每個 run 留下的記錄，以及怎麼從記錄找回當時執行的 core、plugin 與 case。

## Requirements

### Requirement: 每個 run 都留下記錄
Core SHALL 在第一個 case 之前寫入 `run.json`，並在每個 case 結束時把一列結果寫入 `results.jsonl`。中斷的 run SHALL 保留已完成的列、狀態為 `interrupted`，並列出沒有結果的 case。

#### Scenario: 執行中按 Ctrl-C
- **WHEN** 使用者在第二個 case 執行時中斷
- **THEN** 第一個 case 的結果仍在 `results.jsonl`，`run.json` 的狀態是 `interrupted`，exit code 為 130

### Requirement: 記錄指出執行的是哪一份程式
`run.json` 的 `provenance` SHALL 記下 core、plugin 與每個選到的 case 的 hash、安裝方式與 git 狀態。來源不能完全對回一個版本時 `source_fixed` SHALL 為 `false`，並以 `reasons` 說明。Core MUST NOT 因此拒絕執行。

#### Scenario: 有未提交的修改
- **WHEN** 在有未提交修改的 plugin checkout 執行
- **THEN** run 照常執行，`source_fixed` 為 `false`，原因指出有修改

### Requirement: 看不到的範圍要寫在指南
指南 SHALL 說明 hash 不涵蓋的內容：symlink 指向的資料夾、plugin class 所在 package 以外的 package，以及隱藏檔。

#### Scenario: 指南缺少一項限制
- **WHEN** 指南刪掉其中一項說明
- **THEN** 指南測試失敗

### Requirement: Testbed 只記錄 plugin 列出的值
Core SHALL 記錄 testbed 檔的路徑、hash 與產生它的 plugin，但只記錄 plugin 在 `testbed_report_keys` 列出的值。

#### Scenario: Testbed 含有密碼
- **WHEN** testbed 有一個沒有列在 `testbed_report_keys` 的值
- **THEN** 該值不出現在 `run.json`
