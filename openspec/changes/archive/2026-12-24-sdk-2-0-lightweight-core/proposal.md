## Why

Core 0.3.x 裝了約 160 MB，其中大部分是只有單一硬體 plugin 需要的東西：transport、板子工具的包裝、role plan、韌體版本、頻段、試算表與 Copilot SDK。通用的 plugin 用不到它們，卻要理解它們；真正需要的功能（可靠的「結果無法確認」、預設報表、重複執行、可追溯的記錄、只有 wheel 也能寫 plugin 的說明）反而缺少或散在各 plugin。

## What Changes

- **BREAKING**：plugin SDK 升為 `2.0`，`testpilot-core` 升為 1.0.0。`testpilot.api` 移除 22 個名稱；宣告 `1.x` 的 plugin 被拒絕，訊息指出可以留在 `testpilot-core<1.0` 或遷移。
- **BREAKING**：core 不再有 transport、run backend、role plan、開跑 gate、韌體版本、頻段、試算表、audit 指令與內建的模型呼叫。Plugin 直接呼叫自己的工具。
- **BREAKING**：hook 必須剛好回傳 `True`／`False`；沒有分類的失敗依階段是 `FailEnv` 或 `FailTest`。結果無法確認時停止整個 run。
- **BREAKING**：`testpilot run` 以 0、1、2、3 或 130 結束。壞掉的 case 檔與不存在的 `--case` 是錯誤。
- **BREAKING**：安裝程式不再安裝 serialwrap，預設也不安裝任何 plugin；整個環境一次換掉，失敗時放回舊的。
- 新增 `--repeat`、`--duration`、`--stop-on-fail` 與總表。
- 每個 run 都有 `run.json`、`results.jsonl` 與預設報表；plugin 可以提供 template 與欄位。
- 新增選配的 agent 接手：沙箱內的 CLI agent 只能用 plugin 的工具修環境，判定仍由 `verify_env()` 決定。取代 one-shot 的 tier-2 計畫。
- Skill、範本、開發指南與遷移指南隨 wheel 發佈，範例由測試執行。

## Capabilities

### New Capabilities

- `core-domain-neutrality`：core 不含領域知識，安裝保持輕量。
- `run-repeat`：重複執行、總表與 exit code。
- `run-provenance`：每個 run 的記錄與它執行的程式來源。
- `report-channel`：預設報表、template、plugin 欄位與 reporter。
- `agent-takeover-boundary`：agent 接手的條件、沙箱、工具與稽核。
- `plugin-authoring-guidance`：隨 wheel 發佈、由測試保證正確的說明。

### Modified Capabilities

- `core-owned-execution-loop`、`plugin-runner-reporter-separation`：唯一的執行方式、精確的回傳值、`run(context)`。
- `plugin-sdk-public-api`、`versioned-plugin-contract`：SDK 2.0 的表面與相容規則。
- `plugin-cli-registration`、`plugin-entry-points-discovery`、`plugin-sample-reference`：不再具名特定 plugin；路徑模式。
- `managed-installation`、`offline-install-bundle`、`release-governance`：整個環境一次換掉、自己的 manifest、不標為 latest 的 release。

### Removed Capabilities

- `audit-mode`、`azure-agent-cost-report`、`dut-version-manifest-reporting`、`run-backend-abstraction`、`wifi-llapi-alignment-guardrails`、`wifi-llapi-operational-cli`

## Impact

- 所有既有 plugin 都要遷移，或留在 `testpilot-core<1.0`。步驟見 `docs/migration-2.0.md`。
- 呼叫 `testpilot run` 的 script 與 CI 會收到新的 exit code。
- 舊的安裝程式放進受管理環境的 serialwrap，更新後就沒有了。
- 相關 issue：#66、#68、#70、#71、#72、#73、#74、#75。#34、#35、#59、#69 的 transport 部分隨程式移到 plugin。
