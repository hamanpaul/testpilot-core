---
type: fix
scope: core
---
用路徑執行 plugin 時，專案裡的其他模組也用該路徑下的版本。以前同一個 plugin 若另外安裝過，第二個最上層 package 會沿用安裝的那一份，判定可能因此出錯。
