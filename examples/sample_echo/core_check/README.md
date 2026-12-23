# core_check：驗證 testpilot-core 本身的 plugin

不需要任何硬體。每個 `cases/*.yaml` 描述一個行為不正確的小 plugin，以及外部
觀察者應該看到的結果。執行時會另外啟動一個 core 行程載入 `probe/`，由它照案例
的描述動作並記下實際呼叫過的 hook，再跟 `expect` 比對。

`judge.py` 不匯入 testpilot，事後用留下的證據重新比對一次。這一步不能省：如果
core 壞到把所有結果都變成 `Pass`，它也會說自己的檢查通過，只有外部的 judge 看得出來。

```bash
export CORE_CHECK_EVIDENCE=$(mktemp -d)
testpilot --root "$(mktemp -d)" examples/sample_echo/core_check                             # exit 0
testpilot --root "$(mktemp -d)" examples/sample_echo/core_check --case control-must-fail    # exit 1
(cd examples/sample_echo/core_check && python -m testpilot_core_check.judge "$CORE_CHECK_EVIDENCE")
```

`control-must-fail` 只在指名時執行，它的期望值是故意寫錯的，結果必須是失敗。

## 版本

`pyproject.toml` 的 `testpilot-core` 與 `plugin.py` 的 `api_version` 釘在同一個
core 版本，以現行 release 為準；開發新版 core 時，兩處一起升。
