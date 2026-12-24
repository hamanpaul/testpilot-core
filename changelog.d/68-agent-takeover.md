---
type: feat
scope: takeover
issue: 68
---
環境準備失敗時，plugin 可以用 `request_takeover()` 請 core 在沙箱裡啟動 CLI agent。Agent 只能用 plugin 給的工具，修好與否仍由 `verify_env()` 決定。支援 claude、codex、copilot、pi、grok、agy；預設全部關閉，每個 CLI 的版本、模型與 effort 都要先用 `testpilot agent-check` 通過一次。沒有支援 Gemini CLI：Google 已在 2026-06-18 停止它的個人帳號登入，由 `agy` 取代。
