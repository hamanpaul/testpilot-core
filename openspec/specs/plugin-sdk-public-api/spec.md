# plugin-sdk-public-api Specification

## Purpose
定義 `testpilot.api` 作為 plugin 的唯一公開契約表面:規範哪些符號對 plugin 承諾穩定、plugin MUST 透過 `testpilot.api`取用。未經 `testpilot.api` 匯出之符號即為 core 私有,不對 plugin 承諾。

## Requirements

### Requirement: testpilot.api 是唯一公開的表面
`testpilot.api.__all__` SHALL 列出對 plugin 承諾穩定的全部名稱，每個名稱都 MUST 能從 `testpilot.api` 取得，並寫在開發指南。其他模組都是 core 內部。SDK 2.0 MUST NOT 匯出 transport、run backend、role plan、開跑 gate、試算表或頻段的名稱。

#### Scenario: 名稱都存在
- **WHEN** 對 `testpilot.api.__all__` 的每個名稱取值
- **THEN** 全部成功

#### Scenario: 移除的名稱
- **WHEN** plugin 執行 `from testpilot.api import TransportBase`
- **THEN** 得到 `ImportError`；遷移指南列出這個名稱的替代做法

### Requirement: 移除名稱是 major 變更
從 `testpilot.api` 移除名稱，或改變 hook 的意義，SHALL 提高 `API_VERSION` 的 major，並在遷移指南列出每個移除的名稱。

#### Scenario: SDK 1.x 的 plugin
- **WHEN** 宣告 `api_version = "1.7"` 的 plugin 在 SDK 2.0 載入
- **THEN** 以 `IncompatiblePluginError` 拒絕，訊息說明可以留在 `testpilot-core<1.0` 或遷移
