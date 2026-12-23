## MODIFIED Requirements

### Requirement: 專案提供最小可運行 sample plugin 作為 SDK 對照範例

專案 SHALL 提供一個不需要硬體的 sample plugin，以獨立的發布單元存在（不進 core wheel），經 `entry_points`（group `testpilot.plugins`）被發現，且其生產碼 SHALL 只依賴 `testpilot.api`。sample SHALL 能對其範例 case 產出 Pass，並示範自己的報表 template。

#### Scenario: pip 安裝後被 host 發現

- **WHEN** 安裝 `testpilot-core` 與該 sample，並執行 `testpilot list-plugins`
- **THEN** 結果包含 `sample_echo` 與 `sample_echo_html`，且 `testpilot list-cases sample_echo` 列出其範例 case

#### Scenario: 範例 case 產出 Pass verdict

- **WHEN** 執行 `testpilot run sample_echo --case echo-hello`
- **THEN** 該 case 評定為 Pass

#### Scenario: sample 僅依賴公開 SDK 表面

- **WHEN** 靜態掃描 sample 生產碼的 import
- **THEN** 來自 testpilot 的 import 只有 `testpilot.api`
