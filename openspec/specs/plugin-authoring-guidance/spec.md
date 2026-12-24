# plugin-authoring-guidance Specification

## Purpose

定義隨 wheel 發佈的 plugin 撰寫說明必須包含什麼，以及怎麼保證它與程式一致。

## Requirements

### Requirement: 只有 wheel 也能寫 plugin
Wheel SHALL 包含 skill、可以直接複製的 plugin 範本、報表 template、開發指南與遷移指南，`testpilot skill` SHALL 印出 skill 的路徑。指南 MUST NOT 要求讀 core 的原始碼或其他 plugin。

#### Scenario: 照指南從零開始
- **WHEN** 在只有 wheel 與其相依的環境，照順序執行指南標記為可執行的區塊
- **THEN** 每個區塊的輸出都符合指南所寫

#### Scenario: 範本可以建置與執行
- **WHEN** 從安裝好的 wheel 複製範本，建置、安裝並執行
- **THEN** plugin 出現在 `list-plugins`；因為還沒有操作任何目標，結果是 `FailConfig`

### Requirement: 指南與程式一致
測試 SHALL 檢查指南的公開名稱、step 結果的欄位、報表欄位、SDK 版本，以及版本 pin 都符合目前的 core。

#### Scenario: 新增公開名稱卻沒寫進指南
- **WHEN** `testpilot.api.__all__` 多一個名稱而指南沒有
- **THEN** 指南測試失敗

### Requirement: 遷移指南列出每個移除的名稱
遷移指南 SHALL 對每個從 `testpilot.api` 移除的名稱給出替代做法，並說明從 0.3.x 更新要執行新版的 `install.sh`。

#### Scenario: 少一個名稱
- **WHEN** 遷移指南沒有某個移除的名稱
- **THEN** 指南測試失敗
