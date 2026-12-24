## Context

正式的行為在 `specs/`，plugin 作者的說明在 `docs/plugin-dev-guide.md`。這裡只記錄決策、理由，以及和 issue 文字不同的地方。

## Goals / Non-Goals

**Goals**：core 只留通用的執行、記錄與報表；安裝大小降到十分之一以下；結果無法確認時不會變成通過；只有 wheel 的 agent 也能寫出 plugin。

**Non-Goals**：template 引擎、資料庫、平行執行、備援 CLI、退避重試、case 檔裡的重複設定、環境失敗次數上限、回復舊版的指令、板子工具的包裝。

## Decisions

1. **領域程式離開 core，不留相容層。** 相容層要保留全部相依，大小與維護成本不會下降。舊 plugin 用 `testpilot-core<1.0`。
2. **SDK 是 2.0，套件是 1.0.0。** 兩個號碼本來就獨立；`<1.0` 剛好能擋住舊 plugin。
3. **Core 不猜測命令是否完成。** 1.x 從結果的字詞判斷，會中止正確的 run，也會漏掉沒見過的寫法。現在由 plugin 明確說明。
4. **沒有分類的失敗依階段歸類。** `Inconclusive` 只留給例外，否則多數失敗都落在那裡，沒有資訊。
5. **Core 的迴圈與 plugin 的 runner 用同一個 context。** 記錄、停止與報表的規則只寫一次。
6. **預設報表也是一個 template。** 內建與自訂報表走同一段程式。
7. **Agent 接手由 core 執行。** 只有擁有那個程序，core 才能證明沒有東西還在執行，之後的 `verify_env()` 才可信。
8. **安裝時整個環境換掉。** 在原環境上修改，失敗時會留下一半新一半舊。
9. **預設 manifest 不列 plugin。** Core 的發佈不應該知道哪些 plugin 存在。
10. **沒有呼叫者的 1.x 模組暫時保留**（舊的 reporter、用量記錄、tier-2 計畫、advisory），因為既有測試固定了它們。刪除是下一次的工作，不影響安裝大小的目標。

### 和 issue 文字不同的地方

| Issue | 文字 | 這裡 | 理由 |
|---|---|---|---|
| #34、#59、#69 | 修正 transport | 程式離開 core | #72 |
| #35 | 執行輸出要有重要欄位 | 只記錄 plugin 列在 `testbed_report_keys` 的值，加上檔案的路徑、hash 與產生它的 plugin | testbed 可能有密碼 |
| #66 G4 | 不整批刪除 serialwrap、role plan 與 testbed | 除了 testbed 都刪除 | #72 較新 |
| #66 G3 | 驗證硬體 plugin | 在 1.x 的最後一版上跑它們自己的測試；在 2.0 上只確認拒絕載入的訊息 | 它們 import 已移除的名稱，要先遷移 |
| #68 | 系統上的每個 CLI、最新的模型與最高的 effort | 六個 adapter；對確切的版本、模型與 effort 通過 `agent-check` 之前都不啟用。六個都已用真的登入通過。沒有 Gemini CLI 的 adapter：Google 在 2026-06-18 停止它的個人帳號登入，由 `agy` 取代。copilot 預設 `claude-opus-4.8` | `agent-check` 需要 owner 的登入。claude 與 grok 會列出模型拿到的工具；`agy` 的清單是固定的，所以只檢查它實際呼叫過的。另外用假的模型伺服器查 claude、codex、copilot、pi、agy 送給模型的工具：只有 plugin 的工具，加上不能執行命令的附加項目（claude 與 pi 的佔位工具；codex 的 `tool_search` 與 MCP resource 查詢；agy 的 MCP resource 查詢與背景工作管理）。偽造的內建工具呼叫都被拒絕。grok 沒有做偽造測試；它能從檔案讀取工具參數，用 `--deny Read(/**)` 擋住，並以真的登入試過 |
| #68 | Core 只定義介面 | Core 也執行工具伺服器：提供 plugin 的工具、計算次數、截短過長的結果 | 一份有測試的實作，而不是每個 plugin 一份 |
| #68 | 限定一個實體裝置、一個來源、少量進行中的命令 | Core 只保證一次一個呼叫；裝置與來源由 plugin 的工具負責 | Core 不認識裝置 |
| #68 | 環境失敗時接手 | 只在最後一次嘗試、`setup_env()` 或 `verify_env()` 剛好回傳 `False` 之後。超過時間才修好仍是 `FailEnv` | 多一次嘗試會把修好的環境重設 |
| #68 | Plugin 呼叫這個界線 | Plugin 要求，core 呼叫 | 見決策 7 |
| #68 | Tier-2 棄用 | 名稱保留，core 不呼叫 | 既有測試 |
| #68 | 沒有憑證進入記錄 | Core 自己不寫入憑證。工具參數標為 `writeOnly` 或沒有宣告時，記錄只留 `<hidden>`；其他由 CLI 送出的內容照樣保存，指南要求分享前先看過 | Core 無法辨認任意文字裡的憑證 |
| #68 第 4、6 項 | 保留一次真實的接手記錄；agent 只碰得到指定的埠 | 六個 CLI 都在模擬台架的環境失敗時接手過，修好後同一次嘗試繼續並通過；記錄摘要在 #68。還沒有在真的板子上做過。沙箱裡沒有裝置、也沒有 host 的 socket；哪一個埠由 plugin 的工具固定 | 真的板子需要一個已遷移到 2.0 的硬體 plugin |
| #69 | 匯出功能不變 | 匯出功能不存在 | #72 |
| #70 第 2 項 | 原始結果放在哪裡都不能算通過 | 只有 plugin 宣告的才算 | 見決策 3。Core 移除通訊層後不再解讀命令結果，看不到 plugin 沒說的事；差別寫在 #70 |
| #71 | 三條執行路徑 | 剩兩條，都寫記錄。直接呼叫 `run_pipeline()` 不寫 | 第三條已刪除；`run_pipeline()` 不是一個 run |
| #72 | Plugin 的收據與 core 無關 | 放在 `transport_result` 的收據仍會讀取 | 既有測試；不需要猜測 |
| #72 | 訊息寫「留在 0.4.x」 | 寫 `testpilot-core<1.0` | v0.4.0 還沒有發佈 |
| #72 | Log 檔的介面 | 每個 case 一個資料夾，`case["_artifact_dir"]` | 沒有更多需求 |
| #72 | 領域程式全部離開 | `scripts/wifi_llapi_strip_oracle_metadata.py` 留在 repository，不在 wheel | 既有測試 |
| #73 | 沒有新選項時行為不變 | Exit code 改變 | 失敗卻以 0 結束，script 無法使用 |
| #75 | 表格用中文欄名 | 英文欄名 | 和其他結果檔用同樣的字 |
| #75 | 修復後通過 | 結果 `Pass`，類型 `PassAfterRemediation` | 判定屬於 plugin，讀者仍看得出修復過 |
| #75 | Template | `{{status}}` 必須出現在區塊以外 | 中斷的 run 不可以看起來像跑完 |
| — | 壞掉的 case 檔略過 | 是錯誤 | 少了 case 的 run 也可能通過 |
| — | 五個安裝與更新的測試 | 換成整個環境替換的測試 | 為了大小，環境裡不再有它們需要的 pip |

## Risks / Trade-offs

- **[Plugin 忘記宣告結果無法確認]** → 指南第 5 節有可以執行的例子，檢查清單也列出；core 不猜測。
- **[硬體 plugin 還沒有 2.0 的版本]** → 1.0.0 不標為 latest，舊安裝不會自己更新到 1.0.0。
- **[Agent 在待測目標上有任意命令的能力時，也能騙過同一個目標上的檢查]** → 指南要求先重啟，或從另一個裝置檢查。
- **[沙箱不隱藏路徑名稱]** → agent 從 mount 表看得到 host 的路徑；寫在指南。
- **[hash 不涵蓋全部]** → symlink 資料夾、第二個最上層 package 與隱藏檔寫在指南。
- **[磁碟已滿時稽核記錄會缺少]** → case 的結果不變，錯誤寫在 log；寫在指南。

## Migration Plan

1. 在這次改動之前的 commit 打 v0.4.0，讓 SDK 1.3 到 1.7 的 plugin 有版本可以留。條件見 `docs/release-flow.md`。
2. 合併，發佈 v1.0.0，不標為 latest。
3. 提高 `install-manifest.yaml` 的 `core.version`。
4. Plugin 各自遷移並發佈；之後才把 1.x 標為 latest。

## Open Questions

- 哪些 CLI 要通過 `agent-check` 並提供，由 owner 決定。
