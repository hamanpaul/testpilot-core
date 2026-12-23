## REMOVED Requirements

### Requirement: run-level 裝置存取經由可換的 RunBackend provider
**Reason**: Core 不再有板子或連線的抽象層，沒有可以替換的後端。
**Migration**: Plugin 直接呼叫它需要的工具；整個 run 的準備放在 plugin 自己的 runner。

### Requirement: 行為層與執行面分離,映射由 provider 持有
**Reason**: Core 不再有板子或連線的抽象層，沒有可以替換的後端。
**Migration**: Plugin 直接呼叫它需要的工具；整個 run 的準備放在 plugin 自己的 runner。

### Requirement: 抽象化不改變對外行為
**Reason**: Core 不再有板子或連線的抽象層，沒有可以替換的後端。
**Migration**: Plugin 直接呼叫它需要的工具；整個 run 的準備放在 plugin 自己的 runner。
