# Plugin 開發指南（SDK 2.0）

這份指南說明 `testpilot-core` 1.x（plugin SDK `2.0`）的 plugin 怎麼寫。它也隨 wheel 安裝：`testpilot skill` 印出 `SKILL.md` 的路徑，指南在同一資料夾的 `references/`。只裝了 wheel 也夠用，不必參考其他 plugin。

標成「可執行」的程式碼區塊都由 core 的測試照順序執行過。從 SDK 1.x 移過來的 plugin 先看[遷移指南](migration-2.0.md)。

## 1. 分工

| 誰 | 負責 |
|---|---|
| Plugin | case 的內容、怎麼操作待測目標、怎麼判定、失敗屬於哪一類、清理 |
| Core | 選 case、依序執行、重試、記錄、報表、重複執行、exit code、agent 接手的沙箱 |

- Core 不認識任何板子、連線方式或產品。要用哪個工具操作待測目標，由 plugin 直接呼叫（第 8 節）。
- Core 不改判定。報表上的 Pass／Fail 就是 `evaluate()` 的結果，或讓 case 提早結束的那個失敗。
- Plugin 只從 `testpilot.api` import。其他模組都是 core 內部，隨時會變。

## 2. 從範本到第一個結果

沒有 `init` 之類的指令；複製隨 wheel 安裝的範本。

<!-- run -->
```bash
cp -r "$(dirname "$(testpilot skill)")/assets/plugin-template" my_plugin
testpilot ./my_plugin; echo "exit code: $?"
```

```text
my_plugin: FAIL (ok)
results: …/plugins/my_plugin/reports/…
exit code: 1
```

範本故意不會通過：它還沒有操作任何目標，結果是 `FailConfig`。專案長這樣：

```text
my_plugin/
  pyproject.toml                    名稱、版本 pin、entry point
  testpilot_my_plugin/
    __init__.py
    plugin.py                       class Plugin
    cases/*.yaml                    一個檔一個 case
    testbed.yaml.example            選配：環境設定的範本（第 9 節）
    agent-config.yaml               選配：重試與時間（第 7 節）
    report.md                       選配：報表 template（第 13 節）
```

`pyproject.toml` 的三個重點：

```toml
[project]
name = "testpilot-my-plugin"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["testpilot-core>=1.0,<2.0"]

[project.entry-points."testpilot.plugins"]
my_plugin = "testpilot_my_plugin.plugin:Plugin"
```

- **版本 pin**：`testpilot-core>=1.0,<2.0`。Core 的大版本改變時，SDK 可能不相容。
- **entry point 的名稱**就是指令用的 plugin 名稱；class 的 `name` 要相同。
- **`api_version`** 是 SDK 版本，不是套件版本。載入條件是大版本相同，而且 core 的小版本不比 plugin 宣告的舊。沒有宣告就不載入。

### 完整的最小 plugin（可執行）

這個 plugin 用一個本機程式當作待測目標，不需要硬體。以下三個檔放進剛才的專案：

<!-- file: my_plugin/testpilot_my_plugin/plugin.py -->
```python
"""Runs every command of a case with the bench tool and looks for the expected texts."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
from typing import Any

from testpilot.api import OutcomeUnknown, PluginBase, fail, load_cases_dir, step_command_lines


class Plugin(PluginBase):
    api_version = "2.0"

    @property
    def name(self) -> str:
        return "my_plugin"

    @property
    def version(self) -> str:
        return "0.1.0"

    def discover_cases(self) -> list[dict[str, Any]]:
        return load_cases_dir(self.cases_dir)

    def verify_env(self, case: dict[str, Any], topology: Any) -> bool:
        tool = topology.resolve("{{TOOL}}")
        if shutil.which(tool) is None:
            return fail(case, "FailEnv", f"bench tool not found: {tool}", reason_code="tool_missing")
        return True

    def execute_step(self, case: dict[str, Any], step: dict[str, Any], topology: Any) -> dict[str, Any]:
        output = ""
        log = Path(case["_artifact_dir"], f"{step['id']}-{case['_attempt_index']}.log")
        for line in step_command_lines(step["command"]):
            try:
                done = subprocess.run(
                    [topology.resolve("{{TOOL}}"), "-c", line],
                    capture_output=True, text=True, timeout=step["timeout"],
                )
            except subprocess.TimeoutExpired:
                raise OutcomeUnknown(f"{step['id']}: no answer in {step['timeout']} s") from None
            output += done.stdout + done.stderr
            log.write_text(output, encoding="utf-8")
            if done.returncode != 0:
                fail(case, "FailTest", f"{step['id']}: exit code {done.returncode}")
                return {"success": False, "output": output}
        return {"success": True, "output": output}

    def evaluate(self, case: dict[str, Any], results: dict[str, Any]) -> bool:
        output = "\n".join(step["output"] for step in results["steps"].values())
        missing = [text for text in case["pass_criteria"] if text not in output]
        if missing:
            return fail(case, "FailTest", f"not in the output: {', '.join(missing)}")
        return True
```

<!-- file: my_plugin/testpilot_my_plugin/cases/example.yaml -->
```yaml
id: greeting
name: The target greets by name
steps:
  - id: greet
    command: "echo hello tester"
pass_criteria:
  - "hello tester"
```

<!-- file: my_plugin/testpilot_my_plugin/testbed.yaml.example -->
```yaml
testbed:
  name: example-bench
  variables:
    TOOL: sh
```

<!-- run -->
```bash
testpilot ./my_plugin; echo "exit code: $?"
```

```text
my_plugin: PASS (ok)
exit code: 0
```

### 兩種執行方式

| 方式 | 指令 | 說明 |
|---|---|---|
| 路徑 | `testpilot ./my_plugin` | 不必安裝。`pyproject.toml` 要恰好有一個 entry point，package 要放在它旁邊 |
| 安裝 | `testpilot run my_plugin` | 先裝進 testpilot 所在的環境 |

用安裝程式裝好的 testpilot 環境沒有 pip。要安裝自己的 plugin，就自己建環境：

```bash
python3 -m venv .venv
.venv/bin/pip install testpilot_core-<version>-py3-none-any.whl ./my_plugin
.venv/bin/testpilot list-plugins
.venv/bin/testpilot list-cases my_plugin
.venv/bin/testpilot run my_plugin
```

建立 plugin 需要 `hatchling`，pip 會自己下載。**改了程式要重新安裝，否則 `testpilot run` 仍執行舊的那份**；開發時用路徑模式，或 `pip install -e ./my_plugin`。

`list-cases` 只看得到已安裝的 plugin。兩種方式都把結果寫到目前資料夾（或 `--root`）的 `plugins/<name>/reports/`。

## 3. Case 檔

`load_cases_dir(self.cases_dir)` 讀 `cases/` 的每個 `*.yaml`／`*.yml`；依檔名排序，檔名以 `_` 開頭的略過。任何一個檔不合格，整批都不執行，訊息會列出全部問題。

| 欄位 | 必填 | 規則 |
|---|---|---|
| `id` | 是 | 在 plugin 內唯一。換成檔名後也不能相同（英數、`.`、`_`、`-` 以外的字元會變成 `_`），不能是 `.` 或 `..`，檔名最長 245 bytes |
| `name` | 是 | 給人看的名稱 |
| `steps` | 是 | 不可空。每個 step 要有自己的 `id`，以及 `command`（字串，或非空字串的 list）或 `action` |
| `steps[].depends_on` | 否 | 只能指向前面的 step。Core 只檢查名稱，不改變順序 |
| `steps[].timeout` | 否 | 秒。沒寫時 core 填入這次嘗試的時間上限（第 7 節） |
| `pass_criteria` | 是 | 不可空的 list。內容的意義由 plugin 決定 |
| `topology` | 否 | 有寫就必須有非空的 `devices` |
| `aliases` | 否 | 字串 list，`--case` 也接受這些名稱 |

其他欄位都是 plugin 自己的，core 不讀。

- **判定條件放在 case 檔**，不要寫死在程式裡。改了條件就要重跑，不能沿用舊結果；`run.json` 記著每個 case 的 hash。
- 自己的欄位在載入時檢查：覆寫 `validate_case(case)`，不合格就 `raise CaseValidationError("…")`；core 在執行前對每個選到的 case 呼叫它，遇到第一個不合格的就停止。`require_non_empty_string`、`validate_string_list`、`require_mapping`、`require_string_mapping`、`require_bool` 可以直接用，都收 `source=` 與 `field=`。`load_case(path)` 讀單一檔。

## 4. 每個階段要回傳什麼

一次嘗試（attempt）的順序：

```text
setup_env → verify_env → execute_step（每個 step 一次）→ evaluate → teardown
```

| Hook | 必須回傳 | 失敗時 |
|---|---|---|
| `setup_env(case, topology)` | 剛好是 `True` 或 `False` | `False` → `FailEnv` |
| `verify_env(case, topology)` | 剛好是 `True` 或 `False` | `False` → `FailEnv` |
| `execute_step(case, step, topology)` | mapping，`success` 剛好是 `True` 或 `False` | `success: False` → `FailTest`，後面的 step 不執行 |
| `evaluate(case, results)` | 剛好是 `True` 或 `False` | `False` → `FailTest` |
| `teardown(case, topology)` | `None`，或說明清理失敗的 mapping（第 6 節） | 整個 run 停止 |

- 回傳 `None`、字串、mapping 或 `1` 都是違反契約：結果是 `Fail`／`FailConfig`，comment 以 `plugin_contract_invalid:` 開頭，不重試，`teardown()` 照常執行，下一個 case 繼續。
- 不要用型別轉換把答案湊成布林值；那會把字串 `"false"` 變成通過。用比較或 `in` 得到真正的布林值。
- Hook 丟出例外 → `Inconclusive`，comment 是 `exception: <文字>`。**例外的文字會原樣寫進報表、`results.jsonl` 與 trace，所以不要把密碼、token 或含登入資訊的網址放進例外文字。**
- `topology` 以關鍵字傳入，參數名稱要照寫。它是 `TestbedConfig`（第 9 節）。
- 每次嘗試拿到的 `case` 是一份複本；在裡面暫存資料不會影響下一次嘗試。

### Step 的結果

Core 只讀這幾個 key，其他 key 原樣交給 `evaluate()`：

| Key | 意義 |
|---|---|
| `success` | 必填，剛好是 `True` 或 `False` |
| `output` | 字串，寫進 `agent_trace/` |
| `command` | 實際執行的命令；沒給就用 step 的 `command` |
| `outcome` | `"completed"`（預設）或 `"unknown"`（第 5 節） |
| `transport_result` | SDK 1.x 的收據，保留給既有程式。Core 只認得第 5 節列出的寫法 |

`evaluate()` 的 `results` 是 `{"steps": {step_id: 該 step 的結果}}`。

### Core 放進 case 與 step 的值

| Key | 意義 |
|---|---|
| `case["_artifact_dir"]` | 這個 case 在這一輪的資料夾，已經建好，路徑是字串。log 與截圖放這裡；沒放東西的資料夾結束時會刪掉。重試共用同一個資料夾，檔名要能區分嘗試 |
| `case["_attempt_index"]` | 第幾次嘗試，從 1 開始 |
| `case["_attempt_timeout_seconds"]` | 這次嘗試的時間上限 |
| `step["timeout"]` | 這個 step 的時間上限 |

**Core 不會中斷超時的 step。** 時間上限要由 plugin 交給它呼叫的工具。

### 選擇失敗類型

```python
return fail(case, "FailEnv", "power supply does not answer", reason_code="psu_silent")
```

`fail()` 記下原因並回傳 `False`，所以可以直接 `return fail(...)`。在 `execute_step()` 裡先呼叫 `fail(...)`，再回傳 `{"success": False, ...}`。

| 類型 | 什麼時候用 |
|---|---|
| `FailTest` | 待測目標做錯了：條件不符、命令回報錯誤 |
| `FailEnv` | 環境不能用：接不上、工具不存在、前置條件不成立 |
| `FailConfig` | case、testbed 或 plugin 設定錯了 |
| `Inconclusive` | 不能歸類，需要人看 |

- 沒有呼叫 `fail()` 時，類型依階段決定（上面的表）。
- 環境的探測不算失敗：`verify_env()` 最後回傳 `True` 時，之前用 `fail()` 留下的原因會清掉。
- `reason_code` 是給程式讀的短代碼，照原樣寫進 trace，不要放私密內容。

## 5. 結果無法確認，絕不是成功

命令逾時、連線中斷、工具被中止時，常常不知道命令有沒有生效。這時不能回報成功，也不能直接重試：重做一次可能造成第二次動作。

兩種說法效果相同：

```python
raise OutcomeUnknown("reboot: no answer in 30 s")           # 任何 hook 都可以
return {"success": False, "outcome": "unknown"}              # execute_step
```

結果是 `FailEnv`，comment 是 `command outcome unknown`；`OutcomeUnknown` 的文字接在後面。Core 不重試、不呼叫 `teardown()`，並停止整個 run（狀態 `aborted`，原因 `command_outcome_unknown`，exit code 3）。先由人確認待測目標的狀態，再重新執行。

Core 只看得到 plugin 說出來的事。工具回報「逾時後以中斷字元救回」時，即使 return code 是 0，也要由 plugin 宣告 `unknown`；把這件事放在自己的 key 裡，core 不會讀。

既有程式可以把收據放在 `transport_result`，但 core 只認得這些寫法：`outcome: unknown`、`outcome: ambiguous`、`outcome: accepted`、`status: accepted`、`partial: true`、`ambiguous: true`、`non_replayable: true`、`input_integrity: uncertain`、`error_code: COMMAND_OUTCOME_UNKNOWN`。**不要用清單以外的寫法：`success` 是 `True` 時，case 就可能通過**，例如 `status: unknown` 或 `timed_out: true`。新的 plugin 只用上面兩種說法。

確定只讀取狀態、重做也沒有影響的命令，逾時可以當作普通失敗：回傳 `{"success": False}`。Core 會再試一次，**第二次成功，結果就是 `Pass`**（comment 是 `pass after retry`）。沒有回應本身就是要抓的問題時，把 `max_attempts` 設成 `1`（第 7 節）。

### 試一次（可執行）

<!-- file: my_plugin/testpilot_my_plugin/cases/slow.yaml -->
```yaml
id: slow
name: A command without an answer is never a pass
steps:
  - id: wait
    command: "sleep 30"
    timeout: 0.1
pass_criteria:
  - "never checked"
```

<!-- run -->
```bash
testpilot ./my_plugin --case slow; echo "exit code: $?"
```

```text
my_plugin: FAIL (aborted)
reason: command_outcome_unknown
exit code: 3
```

## 6. 清理，以及停止整個 run

`teardown()` 在每次嘗試後執行，失敗時也一樣。成功回傳 `None`。清理沒有成功時：

```python
return {"status": "failed", "reason_code": "outlet_still_on", "comment": "outlet 3 did not switch off"}
```

- `status` 是 `"failed"` 或 `"unknown"`；`reason_code` 與 `comment` 必填；可以再加 `transport_result`。其他 key 或其他型別都是 `cleanup_result_invalid`，丟出例外是 `cleanup_exception`。
- 三種情況都停止整個 run：環境狀態不明時，下一個 case 的結果不可信。原本通過的 case 也會變成 `Fail`／`FailEnv`。

知道繼續下去沒有意義或有危險時，由 plugin 停止整個 run：

```python
return fail(case, "FailEnv", "the bench lost power", reason_code="bench_down", abort_run=True)
```

| 參數 | 效果 |
|---|---|
| `abort_run=True` | 不重試，不開始下一個 case，重複執行也停止。`reason_code` 成為 run 的原因 |
| `skip_teardown=True` | 連 `teardown()` 都不呼叫，用在清理本身會寫壞東西的時候。必須同時給 `abort_run=True` |

`reason_code` 用在停止時，只能是 128 個字元內的英數與 `_.:-`，而且以英數開頭；否則原因會寫成 `plugin_failure_abort`。還沒執行的 case 不會得到結果，只列在 `run.json` 的 `unfinished_case_ids` 與 `run-abort.json`。

一般的測試失敗不要停止 run；後面的 case 照常執行。

## 7. 重試與時間

每個 case 預設最多嘗試 2 次。Plugin class 旁邊的 `agent-config.yaml` 可以改：

```yaml
execution:
  retry:
    max_attempts: 3
  timeout:
    base_seconds: 120
    per_step_seconds: 45
    retry_multiplier: 1.25
    max_seconds: 900
```

- 一次嘗試的時間上限：`min(max_seconds, (base_seconds + per_step_seconds × step 數) × retry_multiplier ^ (次數 - 1))`。上例就是預設值，只有 `max_attempts` 不同。
- 重試後通過，comment 會寫 `pass after retry (2/2)`；失敗則加上 `(failed after 2/2 attempts)`。
- 不重試的情況：違反契約、結果無法確認、`abort_run=True`、清理失敗。其他失敗都會再試，不論 `fail()` 給哪一種類型。
- Case 一律依序執行。`mode`、`max_concurrency`、`backoff_seconds` 沒有作用。
- 檔案讀不出來或不是 mapping 時，整個 run 是 `error`。

### 兩次嘗試之間的自動修復（選配）

環境壞掉時可以做固定、安全的修復，例如重新連線。在 `agent-config.yaml` 開啟：

```yaml
hooks:
  enabled_hooks: [on_failure, on_retry]
remediation:
  enabled: true
  allowed_actions: [reconnect]
```

```python
def build_remediation_decision(self, case, failure_snapshot, topology, *, runner=None, remediation_policy=None):
    return {"summary": "reconnect the target", "actions": [{"executor_key": "reconnect"}]}

def execute_remediation(self, case, decision, topology):
    return {"success": reconnect(topology), "comment": "reconnected"}
```

- 失敗類型是環境時，core 呼叫 `build_remediation_decision()` 選動作，在下一次嘗試之前呼叫 `execute_remediation()` 執行。最後一次嘗試選的動作不會執行。
- 在這兩個 hook 裡 `fail()` 沒有作用；要停止整個 run，用下面的 `abort_run: True`。
- `executor_key` 不在 `allowed_actions` 的動作不執行。沒有寫 `allowed_actions` 就不篩選，所以一定要列出來。
- 修復後 core 重新跑一次完整的嘗試；通過的結果是 `Pass`，類型 `PassAfterRemediation`。
- `execute_remediation()` 可以回傳 `abort_run: True` 與 `abort_reason`，表示修不好、整個 run 停止。

## 8. 操作待測目標

Core 沒有通訊層。Plugin 直接呼叫工具，例如第 2 節用 `subprocess.run()`。

- **板子工具的用法看該工具自己的 skill 或說明**，這裡不重複。Core 不檢查工具有沒有安裝；在 `verify_env()` 或 `verify_install()` 檢查。
- 每次呼叫都要有時間上限，用 `step["timeout"]`。`subprocess.run()` 逾時只結束它直接啟動的程式；那個程式再啟動的子程式要由 plugin 結束。
- Return code 0 不等於成功。工具若能回報「被中斷」「只收到一部分」「已接受但未確認」，一定要檢查，並照第 5 節宣告。
- 原始 log 寫到 `case["_artifact_dir"]`。
- 共用的工具程式放在 plugin 的 package 裡，不要從其他 plugin import。

## 9. Testbed：每台環境不同的設定

Plugin 在 class 旁邊附 `testbed.yaml.example`。第一次執行時，core 把它複製成 `<root>/configs/testbed.yaml`，第一行標記它屬於哪個 plugin；使用者改這份檔。

```yaml
testbed:
  name: example-bench
  devices:
    target:
      address: 192.0.2.10
  variables:
    TOOL: sh
```

| 讀法 | 結果 |
|---|---|
| `topology.resolve("{{TOOL}} --help")` | 換成 `variables` 的值；沒有的變數原樣留下並記警告 |
| `topology.get_device("target")` | `devices` 的一項；沒有就是 `KeyError` |
| `topology.variables`、`topology.devices`、`topology.name` | 對應的內容 |
| `topology.raw` | 整份 YAML |

- 同一個 plugin 再次執行時，使用者的修改會保留。換 plugin 時重新複製。
- 使用者自己寫、沒有標記的 `testbed.yaml`，在執行有範本的 plugin 時會改名為 `testbed.yaml.bak`，不會刪除。再發生一次會蓋掉前一份 `.bak`。
- 沒有附範本的 plugin 會用使用者自己的檔；其他 plugin 的檔永遠不會用到。
- `bind_testbed_config(topology)` 與 `bind_project_root(root)` 在選 case 之前呼叫，可以用來提早檢查設定；`bind_testbed_config()` 丟出例外就停止整個 run。

`run.json` 只記 testbed 的路徑與 hash，因為裡面可能有密碼。要讓某些值出現在記錄裡，就用 `testbed_report_keys` 明確列出：

```python
testbed_report_keys = ("testbed.name", "testbed.variables.TOOL")
```

名稱從檔案最外層算起；檔案裡沒有的寫成 `<not set>`。不要列密碼。

## 10. 選 case

預設的 `prepare_run(case_ids)` 呼叫 `discover_cases()`，依 `--case` 篩選；不存在的名稱是錯誤，exit code 2。執行順序是檔名的順序，與 `--case` 的先後無關。需要調整順序或帶資料給自己的 reporter 時才覆寫：

```python
def prepare_run(self, case_ids):
    prepared = super().prepare_run(case_ids)
    prepared.cases.sort(key=lambda case: case.get("priority", 0))
    prepared.artifacts["operator_note"] = "sorted by priority"
    return prepared
```

**自己的 `prepare_run()` 要以 `super().prepare_run(case_ids)` 開始，或在遇到不認識的 id 時自己丟出例外。** Core 不會再檢查；少掉的 case 只在 `run.json` 的 `requested_case_ids` 看得出來，而 run 仍可能是 PASS。

`prepare_run()` 不可以改 case 檔。

## 11. 自己的 runner

多數 plugin 不需要。Core 的迴圈依序執行每個 case，已經包含重試、記錄與報表。只有下列情況才覆寫 `create_runner()`：case 之間要做共同的準備、順序在執行中才能決定，或 case 不能拆成 step。

<!-- file: my_plugin/testpilot_my_plugin/runner.py -->
```python
class Runner:
    def run(self, context):
        for case in sorted(context.cases, key=lambda case: case["id"]):
            context.run_case(case)
```

<!-- append: my_plugin/testpilot_my_plugin/plugin.py -->
```python
    def create_runner(self) -> Any:
        from testpilot_my_plugin.runner import Runner

        return Runner()
```

<!-- run -->
```bash
testpilot ./my_plugin --case greeting; echo "exit code: $?"
```

```text
my_plugin: PASS (ok)
exit code: 0
```

`run(context)` 的回傳值會被忽略；只有 `context` 記下的結果算數。

| `RunContext` | 用途 |
|---|---|
| `cases` | 這一輪選到的 case |
| `run_case(case)` | 用 core 的完整流程執行一個 case，回傳記錄。**要原樣傳入選到的 case**；改過內容會被拒絕 |
| `record(case_id, *, passed, result_type="", duration_seconds=0.0, comment="")` | 記下 plugin 自己執行的 case。沒有重試、契約檢查與逐步記錄，報告的 `source` 是 `plugin_runner` |
| `stop(reason, case_id="")` | 停止這個 run |
| `unfinished_case_ids` | 還沒有結果的 case |
| `records` | 到目前為止的結果 |
| `topology`、`project_root`、`artifact_dir`、`plugin_name`、`run_id`、`round` | 這一輪的環境 |

- 每個 case 在一輪裡只能有一個結果。有 case 沒有結果時，run 不會是 PASS，exit code 是 3。
- `run_case()` 遇到停止條件會丟出例外結束 runner；攔下來也沒有用，之後的每次呼叫都會再丟一次。用 `finally` 做收尾。
- 可以用 `run_case()` 就不要用 `record()`。
- `run_pipeline(case, topology)` 只給 plugin 自己的單元測試用：只跑一次嘗試，不留任何檔案，也沒有 `case["_artifact_dir"]`。開發時試一個 case，用 `testpilot ./my_plugin --case <id>`。

## 12. 執行、重複與結果檔

```bash
testpilot ./my_plugin --case greeting        # 可以重複多個 --case
testpilot ./my_plugin --repeat 20
testpilot ./my_plugin --duration 1h30m       # 到時間後不再開始新的一輪
testpilot ./my_plugin --repeat 20 --stop-on-fail
```

| 選項 | 行為 |
|---|---|
| `--repeat N` | 剛好 N 輪。環境失敗不會讓後面的輪次停下 |
| `--duration T` | `90s`、`45m`、`12h`、`2d`、`1h30m`。進行中的一輪會做完 |
| 兩個都給 | 先到的為準 |
| `--stop-on-fail` | 只在 `FailTest` 後停止 |

結果無法確認、清理失敗或 `abort_run=True` 會停止全部輪次。**不要另外寫外層迴圈**；它看不到這些停止條件，也不會產生總表。

| Exit code | 意義 |
|---|---|
| 0 | 每個選到的 case 都通過 |
| 1 | 有 case 失敗 |
| 2 | 不能開始：指令用法錯誤、沒有這個 case 或 plugin，或 testbed 檔讀不出來 |
| 3 | 沒有完整結果：停止、錯誤，或有 case 沒跑 |
| 130 | 被中斷：Ctrl-C、`SIGTERM`，或終端機關閉。用 `nohup` 執行時，終端機關閉不影響 |

結果在 `<root>/plugins/<name>/reports/`：

```text
<run_id>/
  run.json              狀態、整體結果、原因、版本與來源記錄
  results.jsonl         每個 case 一行，完成一個寫一個
  report.md             或 report.html
  run-abort.json        只有停止時才有
  agent_trace/<case>.json      每次嘗試的命令、輸出與失敗原因
  agent_takeover/<case>.json   只有 agent 接手過才有
  artifacts/<case>/            plugin 自己存的檔
  agent_usage/
repeat-<第一輪的 run_id>/
  summary.json  results.jsonl  report.md
```

中斷時已完成的結果仍在，`run.json` 的狀態是 `interrupted`；程序當掉時停在 `running`。

`summary.json` 的 `same_source` 表示每一輪的程式與 case 是否相同。中途改過 core、plugin 或 case，或有一輪在選好 case 之前就停止，都是 `false`；這時不能把各輪當成同一個版本的結果。

### 這次跑的是哪一份程式

`run.json` 的 `provenance` 記下 core、plugin 與每個 case 的 hash、安裝方式與 git 狀態。`source_fixed: true` 表示來源能完全對回一個 commit，或一個安裝後沒改過的 wheel；否則 `reasons` 說明原因。Wheel 是從哪個 commit 建立的，core 看不出來；從資料夾安裝（`pip install ./my_plugin`）則一律是 `false`。

**正式測試前先 commit**，再用路徑模式、editable 安裝，或從該 commit 建立的 wheel 執行。 有未提交的修改時仍可執行，但記錄會寫 `modified`，結果無法對回一個版本。

記錄看不到的東西，不要讓判定依賴它們：

- plugin 資料夾裡的連結資料夾（symlink）不會展開，裡面的檔不算進 hash。
- 只有 plugin class 所在的最上層 package 會算。同一個專案的第二個最上層 package，在路徑模式與 editable 安裝下不在 hash 也不在 git 狀態裡。
- 隱藏檔（名稱以 `.` 開頭）永遠不算進 hash。判定用的數值不要放在隱藏檔。

## 13. 報表

### 預設：不用寫任何東西

沒有 template 也沒有 reporter 時，core 寫 `report.md`：整體結果、狀態、原因，以及每個 case 每一輪一列的表格，欄位是 Case ID、Duration、Round、Result、Result type，最後列出失敗原因。先用預設報表，真的不夠再換。

### 自己的 template

`report_template()` 回傳一個 `.md` 或 `.html` 檔的路徑。`SKILL.md` 旁邊的 `assets/report-template.md` 可以直接複製。

| 寫法 | 意義 |
|---|---|
| `{{欄位}}` | 填入一個值。空值印成 `—` |
| `{{#rows}}` … `{{/rows}}` | 每個結果重複一次中間的內容 |
| `{{#failures}}` … `{{/failures}}` | 只重複失敗的結果 |
| `{{plugin.<名稱>}}` | `report_fields()` 給的值 |

區塊標記要自己佔一行，不能巢狀。沒有條件、迴圈或運算式。

**整個 run 的欄位**，任何地方都能用：

| 欄位 | 內容 |
|---|---|
| `plugin_name` | plugin 名稱 |
| `run_id` | run 的資料夾名稱 |
| `started_at`、`finished_at` | 開始與結束時間 |
| `status` | `ok`、`aborted`、`error`、`interrupted`。**必須在區塊以外出現一次**，否則不用這個 template：沒跑完的 run 不可以看起來像跑完了 |
| `overall` | `PASS` 或 `FAIL` |
| `reason` | 為什麼結束。普通的一輪跑完是空值；重複執行跑完時是 `requested rounds done` 或 `duration reached` |
| `not_run` | 沒有結果的 case |
| `rounds` | 輪數，以及每種結果各幾輪，例如 `3 (2 Pass, 1 FailEnv)`。一輪有多種失敗時，有 `FailTest` 就算 `FailTest` |
| `agent_cases` | agent 接手過的 case 與結束原因 |

**每列的欄位**，只能在區塊裡用：

| 欄位 | 內容 |
|---|---|
| `case_id` | case 的 id |
| `duration` | 例如 `12.3 s`，包含重試 |
| `round` | 第幾輪 |
| `result` | `Pass` 或 `Fail` |
| `result_type` | 失敗類型；普通的通過是空值；修復後通過是 `PassAfterRemediation` |
| `comment` | 原因 |

- 值會自動跳脫：`.html` 跳脫 HTML；`.md` 另外處理 `|`、反斜線與換行，表格不會壞。Template 本身不跳脫。
- Template 有錯或有不認識的欄位時，core 改寫預設報表，並在報表、`run.json` 的 `report_error` 與畫面指出檔名與行號。測試結果與 exit code 不變。
- 重複執行的總報表也用同一個 template。

### 自己的欄位

`report_fields(row)` 回傳 mapping。Core 先以 `None` 呼叫一次（整個 run），再對每一列呼叫一次；列的值蓋過同名的 run 值。Core 只填入，不解讀。

- `row` 有 `case_id`、`round`、`result`、`result_type`、`duration_seconds`、`attempts_used`、`comment`、`source`、`agent`。重複執行的總報表另外有 `run_id`，也就是那一輪的資料夾名稱。
- `{{#failures}}` 區塊可以用只有失敗列才有的欄位。
- 區塊裡寫錯的 `{{plugin.…}}` 要到有一列填進去時才會發現；`{{#failures}}` 的錯字在全部通過時看不出來。換 template 後，用一個會失敗的 case 試一次。

### 完整範例（可執行）

<!-- file: my_plugin/testpilot_my_plugin/report.md -->
```markdown
# {{plugin_name}} on {{plugin.tool}}: {{overall}} ({{status}})

{{reason}}

| Case | Round | Result | Type | Attempts |
|---|---|---|---|---|
{{#rows}}
| {{case_id}} | {{round}} | {{result}} | {{result_type}} | {{plugin.attempts}} |
{{/rows}}

{{#failures}}
- {{case_id}}: {{comment}}
{{/failures}}
```

<!-- append: my_plugin/testpilot_my_plugin/plugin.py -->
```python
    def bind_testbed_config(self, topology: Any) -> None:
        self.tool = topology.resolve("{{TOOL}}")

    def report_template(self) -> Path:
        return self.plugin_root / "report.md"

    def report_fields(self, row: dict[str, Any] | None) -> dict[str, Any]:
        if row is None:
            return {"tool": self.tool}
        return {"attempts": row["attempts_used"]}
```

<!-- run -->
```bash
testpilot ./my_plugin --case greeting --repeat 2; echo "exit code: $?"
cat plugins/my_plugin/reports/repeat-*/report.md
```

```text
my_plugin: PASS (ok)
exit code: 0
# my_plugin on sh: PASS (ok)
| greeting | 1 | Pass | — | 1 |
| greeting | 2 | Pass | — | 1 |
```

### 其他格式

不是文字的格式，或一個檔不夠時，才覆寫 `create_reporter()`，回傳有 `build_reports(run_result)` 的物件：

```python
class Reporter:
    def build_reports(self, run_result):
        path = run_result.artifact_dir / "report.csv"
        path.write_text("".join(f"{r.case_id},{r.retry.verdict}\n" for r in run_result.cases), encoding="utf-8")
        return {"csv_path": str(path)}
```

- 有 reporter 時，core 不再寫 `report.md`。Reporter 失敗時，core 寫預設報表並註明。
- Run 被中斷、出錯，或沒有任何 case 有結果時，不會呼叫 reporter；core 寫自己的報表。
- 每一輪可能建立一次以上，所以建構時不要寫檔。
- `RunResult` 有 `cases`、`run_id`、`run_date`、`plugin_name`、`plugin_version`、`artifact_dir`、`agent_trace_dir`、`round`、`status`、`cases_count`、`execution_policy`，以及 `prepare_run()` 給的 `artifacts`。`cases` 的每一項有 `case_id`、`case` 與 `retry`；`row()` 回傳的一列和 `report_fields(row)` 收到的相同。
- 格式用的套件由 plugin 自己宣告在 `dependencies`。

## 14. Agent 接手（選配）

最後一次嘗試的 `setup_env()` 或 `verify_env()` 回傳 `False` 時，plugin 可以請 core 啟動一個 CLI agent 來修環境。Agent 只能用 plugin 給的工具；它說修好了不算數，core 會再呼叫一次 `verify_env()`，回傳 `True` 才繼續同一次嘗試。

<!-- append: my_plugin/testpilot_my_plugin/plugin.py -->
```python
    def request_takeover(self, case: dict[str, Any], failure: dict[str, Any], topology: Any) -> Any:
        from testpilot.api import AgentTool, StopTakeover, TakeoverRequest

        def look(arguments: dict[str, Any]) -> str:
            name = arguments.get("name")
            if name not in ("power", "link"):  # the schema does not protect the bench, this line does
                return "name must be power or link"
            return f"{name}: ok"

        def ready(arguments: dict[str, Any]) -> str:
            raise StopTakeover

        return TakeoverRequest(
            goal=f"The bench is not ready: {failure['comment']}. Find out why, then call ready.",
            tools=[
                AgentTool("look", "Read one state of the bench", {
                    "type": "object", "properties": {"name": {"enum": ["power", "link"]}}, "required": ["name"],
                }, look),
                AgentTool("ready", "Say that the bench can be checked again", {"type": "object", "properties": {}}, ready),
            ],
            seconds=600, max_tool_calls=30,
        )
```

**工具與限制都是 plugin 的責任。** 工具在沙箱外、以 plugin 的權限執行：

- 每個參數都要自己檢查；`input_schema` 只是告訴模型怎麼填。
- 工具只能碰到這個 case 的待測目標，不能碰 case 檔、判定或其他裝置。Core 一次只執行一個呼叫，但不知道有哪些裝置。
- 一次呼叫不可以超過 `call_seconds`（預設 30 秒）。
- 工具的參數、輸出與 `goal` 都不可以有密碼或 token，因為它們會送到 CLI 背後的服務。需要登入時，由工具自己讀取，不要交給 agent。
- 參數會寫進記錄。不想留下的值，在 `input_schema` 的 `properties` 或 `items` 裡標 `"writeOnly": true`；記錄裡會換成 `<hidden>`，schema 沒有宣告的參數也一樣。工具收到的值不變。
- 命令的結果無法確認時 `raise OutcomeUnknown("…")`；整個 run 停止。
- `raise StopTakeover` 表示可以重新檢查。`raise StopTakeover("console_busy")` 表示放棄，並用這個字當原因；例如有人正在用同一個連線。用自己的字，不要用下表中 core 的字：`refused` 表示沒有啟動 agent，報表就不會列出這個 case。
- `seconds` 與 `max_tool_calls` 每次都要給；core 沒有預設值。
- `hidden_paths` 列出一定不能從沙箱看到的路徑；看得到就不啟動。
- Agent 如果能在待測目標上執行任意命令，它也能騙過同一個目標上的檢查。`verify_env()` 前先重啟，或從另一個裝置檢查。

何時會啟動：使用者在 `~/.config/testpilot/agents.yaml` 啟用了一個 CLI，而且 `testpilot agent-check <cli>` 對這個版本、模型與 effort 通過過。支援 `claude`、`codex`、`copilot`、`pi`、`gemini`、`grok`、`agy`；預設全部關閉，其中 `gemini`、`grok`、`agy` 還沒有用真的登入執行過。只支援有 `bwrap` 的 Linux。沒有啟用時不會呼叫 `request_takeover()`，case 照原來的樣子失敗。結果無法確認或 `abort_run=True` 之後也不會啟動。

登入的剩餘時效必須比 `seconds` 多 5 分鐘，否則結束原因是 `refused`。Core 不會更新登入，而 Google 的登入一次只有約一小時，所以長時間無人看著的 run 要先想好用哪個 CLI。`copilot` 與 `grok` 的時效 core 查不到，不會事先檢查。

| 結束 | 結果 |
|---|---|
| 修好，`verify_env()` 回傳 `True` | 繼續執行 step；通過時是 `Pass`，類型 `PassAfterRemediation` |
| `refused`、`timeout`、`tool_budget`、`output_limit`、`agent_error`，或 plugin 給的字 | `FailEnv`，comment `agent take-over ended: <原因>` |
| `outcome_unknown` | 整個 run 停止，exit code 3 |

記錄在 `agent_takeover/<case>.json`：CLI、版本、模型、要求的 effort 與 CLI 自己回報的 effort（`reported_effort`，有些 CLI 不回報）、結束原因與說明（`detail`，例如沒有啟動的理由）、每次工具呼叫、連線紀錄與用量。

- Core 自己不寫入任何憑證，但記錄保存 CLI 送出的內容（工具參數、連線的主機名稱、模型名稱），所以要像 log 一樣看待，分享前先看過。CLI 失敗時最後印出的錯誤只寫在 log，不寫進記錄。
- Agent 只能連到該 CLI 列出的主機，但這擋不住資料送出去：工具的輸出會送到 CLI 背後的服務，core 也看不到加密的內容。Google 的一個主機可以通到它的其他 API，記錄裡只看得到列出的那一個。
- 磁碟滿或資料夾不能寫時，這份記錄會缺少；case 的結果不變，錯誤寫在 log。
- 沙箱擋住檔案內容，但不隱藏路徑名稱：agent 從 mount 表看得到 host 的路徑，其中可能有使用者名稱。

## 15. 其他選配 hook

| Member | 用途 | 預設 |
|---|---|---|
| `version` | plugin 版本，寫進記錄 | `"0.0.0"` |
| `plugin_root`、`cases_dir` | class 所在檔案的資料夾，以及其下的 `cases/`。子類別放在另一個檔時，以那個檔為準 | — |
| `register_cli(registrar)` | 用 `registrar.add_command()`／`add_group()` 註冊 Click 指令。不可以在 import 時讀設定或操作目標 | 不註冊 |
| `verify_install()` | 回傳 `[(ok, "說明"), …]`，`testpilot --verify-install` 會列出 | `[]` |
| `execution_policy(case)` | Core 一律依序執行；宣告其他模式只會得到警告 | `{}` |
| `project_hook_payload(hook_name, payload)` | 在值寫進 trace 與內部 hook 之前遮掉私密內容。Payload 有 `data` 與 `context` 兩部分，要回傳相同形狀；格式錯誤時 case 以 `hook_payload_projection_failed` 停止 | 原樣 |

自己的指令可以重用 core 的執行流程：

```python
import click

from testpilot.api import run_plugin_cases


@click.command("my_plugin")
@click.option("--quick", is_flag=True, help="Only the greeting.")
@click.pass_context
def command(ctx, quick):
    """Run the cases of my_plugin."""
    run_plugin_cases(ctx, "my_plugin", ("greeting",) if quick else ())
```

`run_plugin_cases()` 不會返回：它用第 12 節的 exit code 結束指令，寫在它後面的程式不會執行。

安裝後，註冊的每個指令都是 `testpilot <指令>`。路徑模式只用與 plugin 同名的指令，而且它會取代內建的 `--case`、`--repeat` 等選項；`testpilot run <plugin>` 不受影響。不需要自己的選項就不要註冊。

## 16. 公開 API

`testpilot.api` 只有這些名稱：

| 名稱 | 用途 |
|---|---|
| `API_VERSION` | 目前的 SDK 版本 |
| `PluginBase`、`IncompatiblePluginError` | 基底類別；版本不相容時的錯誤 |
| `fail`、`OutcomeUnknown` | 失敗分類；結果無法確認 |
| `PreparedRun` | `prepare_run()` 的回傳值：`cases`、`artifacts`。`no_io` 沒有作用 |
| `RunContext`、`RunResult` | 自己的 runner 與 reporter 收到的物件 |
| `load_case`、`load_cases_dir`、`validate_case`、`CaseValidationError` | 讀取與檢查 case |
| `require_non_empty_string`、`validate_string_list`、`require_mapping`、`require_string_mapping`、`require_bool` | 檢查自己的欄位 |
| `step_command_lines`、`stringify_step_command` | 把 `command` 變成 list；變成一段文字 |
| `case_matches_requested_ids`、`sanitize_case_id` | id 或 alias 是否符合；case id 對應的資料夾名稱 |
| `TestbedConfig` | `topology` 的型別 |
| `AgentTool`、`StopTakeover`、`TakeoverRequest` | Agent 接手 |
| `IReporter`、`MarkdownReporter`、`JsonReporter`、`HtmlReporter`、`generate_reports` | 1.x 的報表類別，保留給既有程式；計數方式改了，見遷移指南第 5 節。新的 plugin 用第 13 節 |
| `CliRegistrar`、`run_plugin_cases`、`get_orchestrator`、`load_registered_plugin` | 自己的 CLI 指令 |
| `run_one_case` | 在程式裡跑一個 case：`run_one_case("my_plugin", "greeting", repo_root=root)`，回傳 mapping：`status`、`overall`、`reason` 和 `run.json` 相同，`results` 是每個 case 的一列 |
| `Tier2Capability`、`Tier2PlanValidationError`、`Tier2RecoveryAudit`、`Tier2RecoveryContext` | 已棄用，見下 |

**已棄用：**

- `build_tier2_remediation_context()`、`execute_tier2_remediation()` 與四個 `Tier2*` 名稱只為了既有的程式能 import 而保留；core 2.0 從不呼叫這兩個 hook。改用 `request_takeover()`（第 14 節）。
- `request_remediation_decision()` 也沒有呼叫者；用 `build_remediation_decision()`（第 7 節）。
