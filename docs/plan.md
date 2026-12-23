# TestPilot Plan

目前的方向是 SDK 2.0 的輕量 core：需求、決策與工作項目在 OpenSpec change `sdk-2-0-lightweight-core`，每項能力的正式需求在 `openspec/specs/`，系統怎麼運作見 [spec.md](spec.md)。

## 不變的決策

1. 判定由 plugin 的程式決定；agent 不決定結果。
2. Core 不含任何板子、通訊方式或產品的知識。
3. Case 預設依序執行，結果無法確認就停止。
4. 對外報表由 plugin 決定；core 永遠保留 `run.json` 與 `results.jsonl`。

## 歷史

2.0 之前的主計畫、R4 到 R6 階段與每日稽核紀錄在 git 歷史中（`git show v0.3.9:docs/plan.md`）。[todos.md](todos.md) 保留當時的項目與狀態；`docs/phases/`、`docs/audit-guide.md`、`docs/enhance-plan-v1.md` 與 `docs/test-plan.md` 也是當時的文件，不描述目前的行為。
