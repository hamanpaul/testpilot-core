<!-- managed-by: hamanpaul/paulsha-conventions@v1.0.17 -->
<!-- 若修改此檔，同步更新 CLAUDE.md / AGENTS.md / GEMINI.md / .github/copilot-instructions.md 四份 -->
policy_version: 1.0.17

# Agent Policy Checklist

本 repo 受 hamanpaul project policy v1.0.17 管轄。
所有 agent 進入 session 時，必須依下列 checklist 行動。

## 本 repo 的 profile
- policy_profile: `flat` （見 `.project-policy.yml`）
- policy_version: `1.0.17`

## 動工前
- [ ] 確認當前分支不是 `main`
  - 若在 `main`，先開 `feature/<slug>` 分支
  - 若在 `feature/*`，可直接工作，或再開 `wt/<feature>/<subtask>`
- [ ] 若本任務跨多個子項，先建議用 `git worktree` 拆開
- [ ] 若本任務對應某 issue（軟性建議，不打斷流程）：用 `gh issue view <N>` 核對該 issue 與本任務相關，分支可命名為 `feature/<N>-<slug>`，開 PR 時於 body 寫 `Closes #N`
  - 查無對應 issue：照常往下做，不需另開 issue、不需停下

## 改 code 時
- [ ] 同一 PR 必須同步更新 `CHANGELOG.md [Unreleased]`
- [ ] 除非可明確標示為 docs-only / test-only / chore，否則不得省略 CHANGELOG
- [ ] code_paths 涵蓋的檔案變動皆視為 code change
- [ ] 評估 `README.md` / `docs/**` 是否需隨本 PR 同步（R-18；行為或介面有變動務必更新，純內部變動可上 `policy-exempt:docs-sync`）
- [ ] R-22：搬移／改名／刪除 code 產物（檔案、`def`/`class`）時，同步更新 `README.md` / `docs/**` 中引用它的段落；無法即時處理上 `policy-exempt:doc-reference` 並附理由

## 改版號時（release 觸發時）
- [ ] 嚴格遵循 `<MAJOR>.<MINOR>.<PATCH>[-fix.N]`
- [ ] PATCH bump 對應 profile：
  - `stage-driven`: 一個 stage 落地
  - `flat`: 一個 feature batch 完成
- [ ] MINOR bump 需滿足：feature 群組全 landed + 7 天無 hotfix
- [ ] MAJOR bump 需使用者明確核可
- [ ] 若本 PR 將版本 bump 延後（feature 先進 `[Unreleased]`），merge 當下必須**立即**補做對應 release bump（`VERSION` / `policy_version` / 四份 agent 檔 / `managed-by` 標記 / tag / `docs/release-flow.md`），不得留置

## 完成任務（claim done）前
- [ ] `CHANGELOG.md [Unreleased]` 有對應 entry（或 PR 標 `skip-changelog` + 理由）
- [ ] `VERSION` 內容與意圖一致（release label PR 才可偏離 latest tag）
- [ ] `.github/PULL_REQUEST_TEMPLATE.md` checklist 全勾
- [ ] 測試全綠（本 repo: `uv run pytest -q`）
- [ ] `python3 -m policy_check --repo .` 無任何 failure
- [ ] R-17：PR body 若引用 issue（`#N`），必須是 closing-keyword 形式（`Closes/Fixes/Resolves #N`）；只引用不關閉時上 `policy-exempt:issue-link`
- [ ] R-18：code 有變動時已評估並（如需要）同步 `README.md` / `docs/**`，或上 `policy-exempt:docs-sync`
- [ ] R-19：repo 有 `tests/` 時，CI workflow 有實際執行測試（pytest 等）；新增測試套件而 CI 未涵蓋時同步補上
- [ ] R-21：宣告 `tier: shareable` 的 repo 不得含雇主機敏標記（內部代號、裝置型號等）、個人絕對路徑或憑證模式；合法引用上 `secret_scan.allow` 或命中時上 `policy-exempt:secret-scan` 並附理由
- [ ] R-22：docs 對本次刪改 code 產物的引用無懸空（CI 報「本次新破壞」FAIL、陳年 WARN），或上 `policy-exempt:doc-reference`
- [ ] 語言：PR 標題／內文與所有 comment 的語言符合本 repo 規範（見「語言規範」段）
- [ ] 若跳過任何檢查，PR 必須帶對應豁免 label + 理由

## 語言規範（PR / comment）
依 repo 來源決定撰寫語言（用 `git remote -v` 判斷）：
- `github.com/hamanpaul/*`、`github.com/paulc-arc/*` → 一律 **zh-tw**
- arcadyan GitLab → 一律 **en_US**

涵蓋範圍：PR 標題、PR 內文、code review 與 issue 的所有 comment。本 repo 屬 `hamanpaul` → zh-tw。

## 禁止
- 直接 commit 到 `main`
- 建立不符合命名規則的分支（必須 `feature/<slug>` 或 `wt/<feature>/<subtask>`）
- 發明新 `policy-exempt:*` label（**只能用 policy 列舉的白名單**）
- 修改本檔而不同步其他三份 agent convention 檔

## Exemption Labels 白名單
僅允許使用以下 labels 豁免對應規則（其他一律視同未豁免）：
- `policy-exempt:readme-sections` — R-02 README 必備段落
- `policy-exempt:changelog-format` — R-04 CHANGELOG 格式
- `policy-exempt:pr-title` — R-10 PR title conventional-commit 格式
- `policy-exempt:branch-name` — R-12 分支來源規則
- `policy-exempt:agent-files` — R-13 agent convention files 存在
- `policy-exempt:cli-help` — R-16 CLI help 同步
- `policy-exempt:issue-link` — R-17 PR body issue 參照需 closing-keyword 形式
- `policy-exempt:docs-sync` — R-18 code 變動需同步 README/docs
- `policy-exempt:ci-tests` — R-19 repo 有測試則 CI 必須執行
- `policy-exempt:secret-scan` — R-21 機密掃描（tier=shareable 命中雇主標記）
- `policy-exempt:doc-reference` — R-22 文件懸空引用（doc dangling reference）
- `skip-changelog` — R-09 code 變動要求 CHANGELOG entry（特殊用途，需附理由）
- `wip` — R-11 自動通過 PR body checkbox 未全勾（work in progress）

## Doc-alignment review（PR review 時）
review 變更時，除了 R-22 抓得到的懸空引用，另留意**語意陳舊**：引用都還在、但 docs 描述了已被這次變更改掉的架構／行為；發現時於 PR 留言指出、建議作者更新。Advisory，不擋 merge。建議將 GitHub Copilot 設為 PR reviewer 以啟用此層。

## TestPilot 專案專屬

# TestPilot Development Guidelines

policy_version: 1.0.17

這個 repository 是 `testpilot-core`：執行 plugin 測試的通用 core，以及 plugin SDK。系統怎麼分工見 `docs/spec.md`；怎麼寫 plugin 見 `skills/testpilot-plugin-authoring/SKILL.md` 與 `docs/plugin-dev-guide.md`。

## 不可違反的界線

1. Core、wheel、template 與 skill 不含任何板子、通訊方式、韌體、頻段、產品或特定 plugin 的名稱與規則；`tests/test_core_neutrality.py` 會檢查。需要那些知識的程式放在 plugin。
2. 判定只來自 plugin 的 `evaluate()` 與 `verify_env()`。Core 與 agent 都不改判定。
3. 結果無法確認的命令不是成功：不重送、不重試、不 teardown，並停止整個 run。
4. 執行期相依只有 `click` 與 `pyyaml`；`scripts/check_installed_size.py` 會檢查相依與大小。
5. Plugin 只能用 `testpilot.api` 的名稱。改動那裡的名稱、hook 或 case 檔的意義，要更新 `API_VERSION`、開發指南與遷移指南。

## Project Structure

```text
src/testpilot/  api（公開 SDK）、core、reporting、schema、takeover、install、cli.py
plugins/_template/              給 plugin 作者複製的範本，隨 wheel 發佈
examples/sample_echo/           不需要硬體的完整 plugin 與 core_check
skills/testpilot-plugin-authoring/   給 agent 的 skill，隨 wheel 發佈
docs/                           開發指南與遷移指南也隨 wheel 發佈
openspec/                       需求與進行中的 change
scripts/                        安裝、離線包、版本與大小檢查
```

## Commands

```bash
uv sync --extra dev --locked
.venv/bin/python -m pytest -q tests examples/sample_echo/tests
openspec validate --all
testpilot --version
testpilot list-plugins
testpilot run <plugin> --case <case-id>
testpilot wifi_llapi          # plugin 自己註冊的指令；這個 plugin 在另一個 repository
testpilot examples/sample_echo/core_check   # 路徑模式；驅動另一個真實的 core 程序
```

測試不得連接真實裝置、呼叫真實的 agent CLI，或更動使用者自己的安裝。

## 修改時

1. Python 3.11 以上，型別標註優先；只做必要的改動，不順手重構。
2. 新功能與修正先有會失敗的測試。Core 保持每一行、每一個分支都有測試。
3. 使用者看得到的改動，在 `changelog.d/` 加一個檔；不直接改 `CHANGELOG.md` 的日期段落。
4. 改 CLI 說明後，用 `scripts/policy_cli_help.sh` 的輸出更新 README 的兩個說明區塊。
5. 指南裡標成可執行的區塊由 `tests/test_guidance.py` 執行；改了行為就一起改指南。
6. 這四份 agent 檔的內容必須逐位元組相同。

## 版本與發佈

1. 版本在 `VERSION`，`src/testpilot/__init__.py` 要一致，tag 是 `vX.Y.Z`。`testpilot.api.API_VERSION` 是另一個號碼。
2. 只對已合併到 `main` 的 commit 打 tag；tag 觸發建置與發佈。步驟見 `docs/release-flow.md`。
3. Plugin 必須宣告 `api_version = "<major>.<minor>"`；major 不同，或 plugin 要求的 minor 比 core 新，都以 `IncompatiblePluginError` 拒絕。

## Todo 與規劃文件

1. `docs/todos.md` 是待辦看板。非 Plan Mode 不增減項次、不調整 ID，只更新狀態與必要註記。
2. 進行中的設計寫在 `openspec/changes/`；`docs/plan.md` 只指向它。
3. `docs/superpowers/**`、`docs/phases/**` 與 `openspec/changes/archive/**` 是歷史紀錄，不改寫。

## Agent 修復環境

1. Agent 接手（`request_takeover()`）預設關閉，由操作者在自己的 `agents.yaml` 啟用。只在最後一次嘗試的環境失敗後執行，一律在沙箱內，只能用 plugin 提供的工具；之後 core 一定重新執行 `verify_env()`。
2. 兩次嘗試之間的固定修復（tier-1）由 plugin 提供動作，不得改 case 內容、step 命令或通過標準。
3. 舊的 one-shot 計畫已棄用，core 不會呼叫；tier-2 必須由 plugin 明確 opt-in，`agent-config.yaml` 裡的 remediation tier-2 trigger 與 budgets 只為相容而讀取。不要在上面加功能。
4. Agent 介入過的 case 都要看得出來：接手寫在結果的 `agent` 欄位與 `agent_takeover/`，舊路徑標記 `agent_recovered`。
5. 憑證、金鑰與登入檔不得進入版本控制、記錄或報表。

## 本機檔案

`plugins/*/reports/`、`configs/testbed.yaml`、試算表與比對輸出只留在本機，不 commit。
