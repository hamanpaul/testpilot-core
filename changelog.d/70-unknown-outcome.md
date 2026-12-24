---
type: fix
scope: core
issue: 70
---
命令結果無法確認時，絕不會變成通過：plugin 用 `OutcomeUnknown` 或 `"outcome": "unknown"` 說明後，core 不重試、不清理，並停止整個 run。Hook 必須剛好回傳 `True`／`False`，其他值是 `FailConfig`；step 失敗的 case 不會因為缺少說明文字而通過。
