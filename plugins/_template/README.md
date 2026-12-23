# Plugin 範本

`testpilot skill` 指出的資料夾裡，`assets/plugin-template/` 是同一份範本加上 `pyproject.toml`。複製那一份：

```bash
cp -r "$(dirname "$(testpilot skill)")/assets/plugin-template" my_plugin
testpilot ./my_plugin
```

範本會以 `FailConfig` 結束，因為它還沒有操作任何目標。改寫標了 `TODO` 的部分，再換掉 `cases/example.yaml`。

每個 hook 要回傳什麼、報表與其他選配功能，見同一份 skill 的 `SKILL.md` 與 `references/plugin-dev-guide.md`。寫完後刪掉這個 README。
