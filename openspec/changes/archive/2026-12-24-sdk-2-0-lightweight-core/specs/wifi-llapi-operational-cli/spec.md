## REMOVED Requirements

### Requirement: Primary wifi_llapi command shares normal run behavior
**Reason**: Core 不提供特定 plugin 的指令或說明。
**Migration**: 用 `testpilot run <plugin>`；想要自己的指令時，plugin 用 `register_cli()` 註冊。

### Requirement: wifi_llapi help shows fixed operational format
**Reason**: Core 不提供特定 plugin 的指令或說明。
**Migration**: 用 `testpilot run <plugin>`；想要自己的指令時，plugin 用 `register_cli()` 註冊。

### Requirement: README and skill prefer installed command
**Reason**: Core 不提供特定 plugin 的指令或說明。
**Migration**: 用 `testpilot run <plugin>`；想要自己的指令時，plugin 用 `register_cli()` 註冊。
