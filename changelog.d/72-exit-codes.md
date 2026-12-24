---
type: change
scope: cli
issue: 72
---
BREAKING: `testpilot run` 的 exit code 改成 0（全部通過）、1（有 case 失敗）、2（不能開始）、3（沒有完整結果）、130（被中斷）。原本失敗時多半也回傳 0；呼叫 testpilot 的 script 要跟著改。
