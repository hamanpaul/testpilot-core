## 1. Core

- [x] 1.1 移除 transport、run backend、role plan、開跑 gate、頻段、試算表、audit 指令與內建的模型呼叫
- [x] 1.2 Core 的迴圈、`RunContext` 與精確的 hook 回傳值
- [x] 1.3 結果無法確認時停止整個 run
- [x] 1.4 `run.json`、`results.jsonl` 與來源記錄
- [x] 1.5 預設報表、template 與 plugin 欄位
- [x] 1.6 重複執行、總表與 exit code
- [x] 1.7 Agent 接手：沙箱、工具伺服器、連線限制與七個 adapter
- [x] 1.8 安裝時整個環境換掉；離線包不含板子工具

## 2. 說明與規格

- [x] 2.1 Skill、開發指南、遷移指南與範本，並由測試執行範例
- [x] 2.2 README、規格書、發佈流程與四份 agent 檔
- [x] 2.3 修復四份無法通過驗證的規格，處理舊的 change

## 3. 整合

- [x] 3.1 合併審查發現的修正，`src/testpilot` 每一行與每一分支都有測試
- [x] 3.2 加入 `test-mapping.json`：0.3.x 的每個測試現在由什麼取代；測試本體沒改、但共用資料有改的，列在 `shared_data_changed`
- [x] 3.3 更新 README 的 CLI 說明區塊與 `changelog.d/`
- [x] 3.4 在副本上 archive 這個 change，再正式 archive
- [ ] 3.5 發佈前把 `CHANGELOG.md` 的 `[Unreleased]` 與 1.0.0 之前的五個 fragment（59、61、64、pluginbase、ssh）移到 `[0.4.0]`，再 collate 成 1.0.0

## 4. 需要 owner

- [x] 4.1 只有 wheel 的 agent 從零寫出 plugin（#74）：第一次執行就成功，它指出的說明缺口已補進指南
- [ ] 4.2 對要提供的 CLI 執行 `testpilot agent-check`（#68）
- [ ] 4.3 依 design.md 的順序發佈
