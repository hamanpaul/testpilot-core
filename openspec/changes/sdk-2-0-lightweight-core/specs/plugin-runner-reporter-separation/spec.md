## ADDED Requirements

### Requirement: Plugin 自己的 runner 用 core 的 context
`create_runner()` 回傳 runner 時，core SHALL 呼叫 `runner.run(context)` 並忽略回傳值。Runner SHALL 用 `context.run_case()` 或 `context.record()` 留下結果，每個 case 每輪一個。記錄、報表、停止條件與 exit code SHALL 與 core 的迴圈相同。

#### Scenario: Runner 少記一個 case
- **WHEN** runner 結束時還有選到的 case 沒有結果
- **THEN** run 的狀態是 `error`，整體結果不是 PASS，exit code 為 3

#### Scenario: Runner 攔下停止
- **WHEN** runner 攔下 `run_case()` 的停止例外後繼續
- **THEN** 之後的 `run_case()` 再次丟出例外，run 仍是 `aborted`

#### Scenario: Plugin 自己執行的 case
- **WHEN** runner 用 `context.record()` 記下結果
- **THEN** 記錄的 `source` 是 `plugin_runner`

## REMOVED Requirements

### Requirement: PluginBase create_runner 為執行迴圈 override
**Reason**: 原本的 runner 收到 orchestrator 與零散的參數，而且整個 run 的記錄由 plugin 決定，core 看不到缺少的 case。
**Migration**: 由「Plugin 自己的 runner 用 core 的 context」取代；runner 改成 `run(context)`。
