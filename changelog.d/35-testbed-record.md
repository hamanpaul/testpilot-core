---
type: fix
scope: config
issue: 35
---
`run.json` 記下實際使用的 testbed 檔與它的 hash；`testbed_report_keys` 列出的值才會寫進記錄。沒有標記的 `configs/testbed.yaml` 會改名保留，不再直接蓋掉；放錯的 testbed 路徑會有警告。
