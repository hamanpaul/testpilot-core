# agent-takeover-boundary Specification

## Purpose

定義環境失敗時 CLI agent 可以做什麼、何時啟動、怎麼隔離，以及為什麼它不能決定結果。

## Requirements

### Requirement: Agent 接手預設關閉
Core SHALL 只在下列條件全部成立時啟動 agent：操作者在自己的設定啟用了一個 CLI、`testpilot agent-check` 對該版本、模型與 effort 通過過、plugin 的 `request_takeover()` 回傳請求、這是最後一次嘗試，而且 `setup_env()` 或 `verify_env()` 剛好回傳 `False`。結果無法確認或 run 已要求停止時 MUST NOT 啟動。Plugin MUST NOT 能選擇或改變 CLI、模型、主機或登入。

#### Scenario: 沒有啟用 CLI
- **WHEN** 環境失敗，而且操作者沒有啟用任何 CLI
- **THEN** 不呼叫 `request_takeover()`，case 是 `FailEnv`

#### Scenario: 沒有檢查過的版本
- **WHEN** 啟用的 CLI 版本、模型或 effort 沒有通過 `agent-check`
- **THEN** 結束原因是 `refused`，沒有啟動 agent

### Requirement: Agent 的話不是結果
Agent 結束後，core SHALL 先確定沙箱內沒有程序、也沒有執行中的工具呼叫，才呼叫 `verify_env()`。只有剛好回傳 `True` 時，同一次嘗試的 step 才 SHALL 繼續。時間到了才修好 MUST NOT 算修好。

#### Scenario: Agent 說修好了但沒有
- **WHEN** agent 表示完成，但 `verify_env()` 回傳 `False`
- **THEN** case 是 `FailEnv`

#### Scenario: 工具結果無法確認
- **WHEN** 一個工具丟出 `OutcomeUnknown`，或結束時仍有呼叫在執行
- **THEN** 結束原因是 `outcome_unknown`，整個 run 停止，不呼叫 `verify_env()`

### Requirement: Agent 只能用 plugin 的工具
工具 SHALL 在沙箱外由 plugin 的程式執行，一次一個，次數由 core 計算。時間與次數上限 MUST 由 plugin 每次提供。參數檢查、只操作這個 case 的裝置，SHALL 是 plugin 工具的責任；core 不認識裝置。

#### Scenario: 次數用完
- **WHEN** agent 的呼叫次數達到 `max_tool_calls`
- **THEN** 之後的呼叫被拒絕，結束原因是 `tool_budget`

### Requirement: 沒有沙箱就不啟動
Agent SHALL 只在 `bwrap` 沙箱內執行，並在啟動前證明裝置、host 程序與 socket、其他主機、testpilot 本身與 `hidden_paths` 都碰不到。任何一項沒有通過時 MUST NOT 啟動 agent。Core MUST NOT 提供沒有沙箱的模式。

#### Scenario: 一項檢查沒有通過
- **WHEN** 啟動檢查有一項回報碰得到
- **THEN** 結束原因是 `refused`，並指出是哪一項

### Requirement: 每次接手都有稽核記錄
Core SHALL 把 CLI、版本、模型、effort、結束原因、每次工具呼叫與連線寫入 `agent_takeover/<case>.json`。Core MUST NOT 自己寫入憑證。記錄保存 CLI 送出的內容，指南 SHALL 說明分享前要先看過。記錄無法寫入時，case 的結果 SHALL 不變。 Tool 的 schema 在 `properties` 或 `items` 直接標為 `writeOnly` 的參數，以及 schema 沒有宣告或形狀與宣告不同的參數，Core SHALL 只寫入 `<hidden>`；tool 收到的值 MUST NOT 改變。

#### Scenario: 私密參數
- **WHEN** agent 傳入標為 `writeOnly` 的參數
- **THEN** 記錄中的值是 `<hidden>`，tool 收到原本的值

#### Scenario: 磁碟已滿
- **WHEN** 稽核記錄寫不進去
- **THEN** case 的結果不變，錯誤寫在 log
