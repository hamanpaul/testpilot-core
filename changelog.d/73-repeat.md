---
type: feat
scope: cli
issue: 73
---
`testpilot run` 新增 `--repeat N`、`--duration 12h` 與 `--stop-on-fail`。每輪各留一份結果，最後產生一份總表；環境失敗另外計數，不會讓後面的輪次停下。
