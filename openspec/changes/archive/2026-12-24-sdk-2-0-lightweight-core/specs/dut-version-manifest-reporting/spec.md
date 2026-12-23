## REMOVED Requirements

### Requirement: the core run loop SHALL persist a plugin-provided DUT version manifest
**Reason**: Core 不認識待測裝置，也不知道什麼是韌體版本。
**Migration**: Plugin 自己讀版本，用 `report_fields(None)` 放進報表（見 `report-channel`）。

### Requirement: generic reporters SHALL render a collapsed Environment / Versions section
**Reason**: Core 不認識待測裝置，也不知道什麼是韌體版本。
**Migration**: Plugin 自己讀版本，用 `report_fields(None)` 放進報表（見 `report-channel`）。
