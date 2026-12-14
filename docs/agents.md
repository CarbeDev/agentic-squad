# Agent & Provider Configuration Reference

Role-level provider, model, reasoning effort, timeout, retry, cost cap, fallback, and tool-permission configuration lives in [config/agents.yaml](../config/agents.yaml) and is executed by [factory/providers.py](../factory/providers.py) via Orca (`orca-ide`).

## Supported Providers & Honest Limitations

| Provider | Orca Agent Key | Reasoning Effort | Usage Reporting | Known Limitations |
|---|---|---|---|---|
| `claude` | `claude` | Supported | Supported (when CLI emits metrics) | Requires `orca-ide account add --agent claude` on Foundry |
| `codex` | `codex` | Supported | Supported (when CLI emits metrics) | Requires Codex agent installed in Orca (`orca-ide agent installed`) |
| `gemini` | `gemini` | Not guaranteed | May be `unknown` | Requires Gemini CLI registered in Orca; unknown cost stays explicitly `unknown` |
| `deepseek` | `openai-compatible` | Supported | Supported | Requires an OpenAI-compatible CLI/Orca bridge configured on Foundry |

CarbeTech Factory **never fabricates** unsupported capabilities or unknown token/cost numbers. When an underlying provider or Orca run does not emit token usage or cost, execution telemetry explicitly records `usage.source: "unknown"` and `cost.status: "unknown"` with `cost.usd: null`.

## Role-Level Overrides & Project Overrides

Resolution order (later overrides earlier):
1. `config/agents.yaml` → `defaults`
2. `config/agents.yaml` → `roles.<role>`
3. `config/projects/<id>.yaml` → `agent_overrides.<role>`

## Quota-Aware Recovery Behavior

When a provider returns rate-limit / quota exhaustion errors:
1. `ProviderRouter` marks that provider exhausted in `StateStore` for `quota_cooldown_seconds` (default 300s).
2. If authorized `fallback_providers` are configured for that role and not exhausted, execution automatically retries on the next available fallback provider.
3. If all configured providers are exhausted, execution halts cleanly and escalates (`factory:needs-human`, Agora notification).
4. **Provider failures or quota exhaustion NEVER silently bypass CI, `factory-guard`, code review, security review, or mandatory Founder approvals.**
5. CarbeTech Factory never circumvents provider usage limits or subscription terms.
