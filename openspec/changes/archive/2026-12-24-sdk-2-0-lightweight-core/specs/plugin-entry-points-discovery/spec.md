## ADDED Requirements

### Requirement: 路徑模式直接執行 plugin 專案
`testpilot <資料夾>` SHALL 執行一個有 `pyproject.toml` 與剛好一個 `testpilot.plugins` entry point 的專案，不必安裝，選項與已安裝的 plugin 相同。

#### Scenario: 執行還沒安裝的 plugin
- **WHEN** 執行 `testpilot ./my_plugin --case greeting`
- **THEN** 使用該資料夾的 plugin，結果寫在目前的 root 之下

#### Scenario: 專案有多個 plugin
- **WHEN** 專案宣告兩個以上的 entry point
- **THEN** 以錯誤結束，並列出名稱

## MODIFIED Requirements

### Requirement: plugin 經 entry_points 被發現與載入
testpilot SHALL 經 Python `entry_points`(group `testpilot.plugins`)發現與載入已安裝的 plugin。`PluginLoader.discover()` SHALL 回傳該 group 下所有名稱；`PluginLoader.load(name)` SHALL 取得 `PluginBase` 子類並實例化。Core MUST NOT 掃描 repository 的 `plugins/` 來尋找 plugin。`plugins/_template` 只是範本，MUST NOT 被發現。

#### Scenario: 第三方 pip plugin 被發現
- **WHEN** 一個宣告 `[project.entry-points."testpilot.plugins"]` 的套件安裝於環境
- **THEN** 其 plugin 出現在 `discover()` 結果且可被 `load()`

#### Scenario: in-repo plugin 經 entry_point 註冊
- **WHEN** 只安裝 `testpilot-core`
- **THEN** 沒有任何 plugin；另外安裝 `examples/sample_echo` 後才出現它的 plugin

#### Scenario: _template scaffold 不可 discover
- **WHEN** repo 內存在 `plugins/_template/plugin.py`，但沒有套件註冊它
- **THEN** `discover()` 與 `testpilot list-plugins` 都不列出 `_template`

#### Scenario: 不再掃目錄
- **WHEN** repository 的 `plugins/` 有未安裝的專案
- **THEN** `testpilot list-plugins` 不列出它；只有路徑模式可以執行

## REMOVED Requirements

### Requirement: in-repo plugin 為正規可 import package
**Reason**: Core repository 裡不再有領域 plugin。
**Migration**: Plugin 的 package 結構見 `plugins/_template` 與指南。

### Requirement: 發現機制改變不改變對外行為
**Reason**: 原文只規定改用 entry point 當時兩個 plugin 的輸出不變。
**Migration**: 沒有；那次遷移已完成。
