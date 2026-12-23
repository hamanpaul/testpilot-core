## REMOVED Requirements

### Requirement: Azure readiness automatically controls core agent support
**Reason**: 2.0 移除內建的模型呼叫；core 不再有 provider 設定、規劃或分析階段。
**Migration**: 需要 agent 修復環境時用 `agent-takeover-boundary`；每次接手的用量記在 `agent_takeover/<case>.json`。

### Requirement: Core-owned agent phases are bounded and tool-denied
**Reason**: 2.0 移除內建的模型呼叫；core 不再有 provider 設定、規劃或分析階段。
**Migration**: 需要 agent 修復環境時用 `agent-takeover-boundary`；每次接手的用量記在 `agent_takeover/<case>.json`。

### Requirement: Usage and cost artifacts are exact and additive
**Reason**: 2.0 移除內建的模型呼叫；core 不再有 provider 設定、規劃或分析階段。
**Migration**: 需要 agent 修復環境時用 `agent-takeover-boundary`；每次接手的用量記在 `agent_takeover/<case>.json`。
