---
type: feat
scope: reporting
issue: 75
---
Plugin 沒有自己的報表時，core 產生 `report.md` 表格（case、時間、輪次、結果、結果類型）；plugin 也可以用 `report_template()` 提供 `.md` 或 `.html` 版面。沒有 reporter 的 plugin 現在也會真的執行 case。
