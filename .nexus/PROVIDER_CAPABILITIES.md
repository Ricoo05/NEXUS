# Provider Capabilities (Verified Locally on Windows)

Last updated after PR #1/#2 isolation, CLI-flag, and CI verification. Revalidate before flipping production dispatch on.

| Capability | OpenAI Codex (`codex-cli`) | Google Antigravity (`agy.exe`) |
|---|---|---|
| Installed | `0.179.0-alpha.5.1` on PATH | Desktop app installed; signed CLI `1.6.1` staged in gitignored `.nexus/runtime/tools/agy.exe` (SHA-512 & Windows signature verified). Not on global PATH. |
| Host Authentication | `codex login status` reports ChatGPT sign-in (user later reported subscription credits exhausted; tracked as `confidence: user_reported`, `source: user_report` until CLI confirms) | `agy.exe login --status` reports Google OAuth sign-in on host |
| In-Container Authentication | **READY FOR USER SIGN-IN** — `python -m nexus.auth_setup codex --check` now runs cleanly inside persistent hardened AppContainer `nexus.auth.codex` (sanitized UTF-16LE env, paid keys stripped, zero foreign ACEs, zero creds copied) and reports `authentication: "signed_out"` (exit `1`). Run with `--launch` for `codex login --device-auth`. | **READY FOR USER SIGN-IN** — `python -m nexus.auth_setup antigravity --check` runs cleanly inside persistent hardened AppContainer `nexus.auth.antigravity` (sanitized UTF-16LE env, paid keys stripped, zero foreign ACEs, zero creds copied) and reports `authentication: "signed_out"` (exit `1`). Run with `--launch` for `agy.exe login --no-browser`. |
| Non-interactive Flags (from `--help`) | `codex exec -C <dir> --sandbox workspace-write --json`, `codex mcp add` | `-p`, `--no-server` (embedded server, avoids shared host IPC), `--sandbox`, `--settings <json\|path>`, `--output-format text\|json\|stream-json`, `--input-format stream-json`, `--json-schema`, `--conversation/-r/--resume`, `-c/--continue`, `--print-timeout` |
| ACP Mode (from `acp --help`) | N/A | `--process-per-session`, `--include-default-customizations=false` (excludes host MCP plugins like `agent-bridge`), `--app-data-dir`, `--gemini-dir`, `--sandbox`, `--stdio` |
| Streaming Parser | `nexus/events_parser.py` (`parse_codex_jsonl_line`) drops `reasoning` items and redacts secrets | `nexus/events_parser.py` (`parse_antigravity_stream_line`) drops `thought`/`thinking`/`reasoning` deltas and redacts secrets |
| Cancellation | Local process termination supported; server-side cancellation semantics unverified | Local process termination supported; server-side cancellation semantics unverified |
| Quota Reporting | **`unknown`** — no verified numeric remaining-credit API; no fabricated percentages | **`unknown`** — `agy.exe usage --json` flag exists, exact remaining quota fields unverified |
| Billing & Paid APIs | Separately billed API fallback **disabled by default** (`paid_api_fallback: false`, HTTP `403` + approval queue) | `google-antigravity` Python SDK defaults to `GEMINI_API_KEY`/Vertex (not consumer OAuth); **not installed / disabled by default** |
| Isolation Boundary | MXC blocks file writes & host named pipes, **but** with `network.enabled=true` allowed direct TCP `127.0.0.1` loopback helper. Replaced by non-admin Windows AppContainer (`S-1-15-3-1` only) | Non-admin Windows AppContainer (`S-1-15-3-1` only, inherited capability SIDs stripped via `icacls /inheritance:r`) launches `agy.exe --version`/`--help` (`RC=0`), blocks loopback IPv4/IPv6, named pipes, unassigned file ops, and grandchild `cmd.exe` writes, while reaching HTTPS `:443` |

## Anthropic Claude Code (`claude`) — added on `nexus/claude/provider-claude`

Not yet verified on a live machine: the items below come from the Claude Code CLI documentation and the project owner's spec, and the code paths are covered by mocked tests only.

| Capability | Claude Code |
|---|---|
| Install / discovery | Native installer; `claude.exe` is found on `PATH` or at `%USERPROFILE%\.local\bin\claude.exe`; `--executable` overrides |
| Isolation | Persistent AppContainer `nexus.auth.claude` (`S-1-15-3-1` only), profile dir `...\NEXUS\auth-profiles\claude`, `CLAUDE_CONFIG_DIR` set to it |
| Sign-in | `claude auth login` inside the container (subscription; never `--console`) |
| Status | `claude auth status` JSON + exit code (0 signed in, 1 not); accepted only when `authMethod == "claude.ai"`; `configDirectory` / `loginExpiresAt` surfaced when present |
| Non-interactive | `claude -p --output-format stream-json --verbose --permission-mode acceptEdits --max-turns 40`, `--resume <session>` |
| Streaming parser | `parse_claude_stream_line` drops thinking blocks and tool-result echoes; CLI-reported cost is not converted into quota or billing |
| Quota / billing | `unknown`; no verified programmatic telemetry. Failover relies on real quota, rate-limit and auth error text |
| Stripped env | `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_OAUTH_TOKEN`, Bedrock/Vertex/Foundry selectors, in addition to the OpenAI and Gemini keys |
| Unverified | Exact `stream-json` rate-limit event shape and quota-exhaustion wording: parsers are defensive and unknown text stays `runtime_error` |

## Failover Order

Default `claude -> antigravity -> codex` (configurable, see README). Specialty affinity still applies: backend/core prefers Codex, frontend/docs prefers Antigravity, and the independent review slice goes to a provider that did not write the other slices (Claude by default). Roles follow `ROLE_PREFERENCES` in `nexus/store.py`.

## Fail-Closed Policy

- `dispatch_ready` remains **`false`** (`dispatch_reason: "isolation_unavailable"`) until both providers complete interactive official sign-in inside isolated AppContainer profiles without copying host credentials.
- Never run `--dangerously-skip-permissions` or `--dangerously-bypass-approvals-and-sandbox`.
- Never fabricate token-to-subscription-credit conversions or hidden model reasoning.

Sources: [Codex non-interactive](https://developers.openai.com/codex/noninteractive/), [Codex plans and credits](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan), [Antigravity headless](https://antigravity.google/docs/cli/headless/), [Antigravity authentication](https://antigravity.google/docs/install/?tab=cli), [Antigravity usage](https://antigravity.google/docs/cli/commands/usage/).
