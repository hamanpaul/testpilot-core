---
type: change
scope: install
issue: 72
---
BREAKING: 安裝程式建立全新環境，通過檢查後才換掉舊的，失敗時放回去。預設 manifest 不列 plugin，也不再安裝 serialwrap；舊環境裡的 serialwrap 更新後就沒有了，要自己安裝。從 0.3.x 升級要執行新版的 `scripts/install.sh`，不能用 `testpilot --update`。
