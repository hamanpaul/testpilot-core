# core-domain-neutrality Specification

## Purpose

讓 core 保持通用：沒有任何板子、通訊方式或產品的知識，安裝也保持輕量。

## Requirements

### Requirement: Core 不含任何領域知識
`testpilot-core` 的原始碼、wheel、範本與 skill MUST NOT 含有板子、通訊方式、韌體、頻段、產品或特定 plugin 的名稱與規則。操作待測目標的程式 SHALL 由 plugin 提供。只有遷移指南 MAY 提到已移除的名稱。

#### Scenario: 領域字詞被測試擋下
- **WHEN** core 原始碼或隨 wheel 發佈的檔案出現領域字詞
- **THEN** 中立性測試失敗，並指出檔案與字詞

### Requirement: 核心安裝保持輕量
Core 的執行期相依 SHALL 只有 `click` 與 `pyyaml`，安裝後的大小 MUST NOT 超過 15,999,975 bytes（0.4.0 的十分之一）。CI 與發佈流程 SHALL 對全新的安裝檢查這兩項。

#### Scenario: 多出一個相依
- **WHEN** 新的安裝含有 `testpilot-core`、`click`、`pyyaml` 以外的套件，或超過大小上限
- **THEN** 檢查以非 0 結束，並列出實際大小與套件

### Requirement: Plugin 直接呼叫板子工具
Core MUST NOT 提供 transport、session 或板子工具的包裝。Plugin SHALL 直接呼叫工具，並依 `core-owned-execution-loop` 的規則回報結果無法確認的命令。

#### Scenario: 工具逾時
- **WHEN** plugin 呼叫的工具逾時，而且 plugin 以 `OutcomeUnknown` 回報
- **THEN** core 停止整個 run，不重送命令
