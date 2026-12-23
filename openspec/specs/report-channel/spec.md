# report-channel Specification

## Purpose

定義預設報表，以及 plugin 用 template、自己的欄位或 reporter 改變報表的方式。

## Requirements

### Requirement: 沒有設定時也有報表
沒有 template 也沒有 reporter 時，core SHALL 寫入 `report.md`，含狀態、整體結果，以及每列有 Case ID、Duration、Round、Result 與 Result type 的表格。

#### Scenario: 只有必要 hook 的 plugin
- **WHEN** 執行一個沒有任何報表設定的 plugin
- **THEN** run 資料夾有 `report.md`

### Requirement: Plugin 可以提供一個 template
`report_template()` SHALL 可以回傳一個 `.md` 或 `.html` 檔。Template 只有欄位與 `rows`、`failures` 兩種區塊，MUST NOT 有條件或運算式。填入的值 SHALL 依格式跳脫。`{{status}}` MUST 出現在區塊以外。Template 只能顯示結果，MUST NOT 改變判定。

#### Scenario: Template 有錯
- **WHEN** template 有不認識的欄位，或沒有 `{{status}}`
- **THEN** core 改寫預設報表，指出檔名與行號，測試結果與 exit code 不變

#### Scenario: 值含有標記
- **WHEN** comment 含有 HTML 標記，而且 template 是 `.html`
- **THEN** 報表顯示原文，瀏覽器不會執行它

### Requirement: Plugin 可以加入自己的欄位
`report_fields(row)` SHALL 先以 `None` 呼叫一次取得整個 run 的欄位，再對每一列呼叫。欄位在 template 中是 `{{plugin.<名稱>}}`。

#### Scenario: 每列一個欄位
- **WHEN** plugin 對每一列回傳 `log`
- **THEN** 每列的 `{{plugin.log}}` 是該列的值

### Requirement: 其他格式由 plugin 的 reporter 產生
`create_reporter()` 回傳 reporter 時，core SHALL 呼叫它的 `build_reports()`，不再寫 `report.md`。Reporter 失敗時 core SHALL 寫預設報表並註明。Run 被中斷、出錯，或沒有任何 case 有結果時，MUST NOT 呼叫 reporter，core SHALL 寫自己的報表。

#### Scenario: Reporter 丟出例外
- **WHEN** plugin 的 reporter 失敗
- **THEN** 已有的測試結果不變，`report.md` 註明 reporter 失敗
