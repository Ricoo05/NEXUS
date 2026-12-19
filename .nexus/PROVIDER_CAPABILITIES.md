# Provider capabilities: phase 0

Checked locally on Windows; revalidate before production use.

| Capability | Codex | Antigravity |
|---|---|---|
| Installed | CLI 0.179.0-alpha.5.1 | Desktop 2.42.0.0; CLI 1.6.1 downloaded to ignored `.nexus/runtime/tools/agy.exe`, checksum matched official manifest and Windows signature valid. It is not installed globally or added to PATH. |
| Authentication | `codex login status` reports ChatGPT sign-in; exact billing/remaining quota unknown | Local `agy login --status` reports Google OAuth sign-in; plan and billing unknown |
| Non-interactive | `codex exec`; `--json`; resume/fork documented by installed help | Local help confirms `-p`, JSON/stream-JSON, resume and `--no-server`; an authenticated execution is not yet tested |
| Cancellation | Local process termination is possible; provider-side cancellation semantics unverified | Unverified locally |
| Quota | Remaining quota unknown; no unsupported percentages | Remaining quota unknown; local help lists `usage`, exact reporting not tested |
| Billing | ChatGPT login does not itself prove zero incremental credits; fail closed until budget policy verified | API or cloud billing configuration unknown; no fallback |
| Isolation | Windows MXC bounded commands verified; full-process test passed two-file test, but unrestricted host IPC can bypass boundary | Desktop process/backend, MCP and all file-edit paths unverified |

Sources: [Codex non-interactive](https://developers.openai.com/codex/noninteractive/), [Codex plans and credits](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan), [Antigravity headless](https://antigravity.google/docs/cli/headless/), [Antigravity authentication](https://antigravity.google/docs/install/?tab=cli), [Antigravity usage](https://antigravity.google/docs/cli/commands/usage/). Documentation describes potential support, not proof of installed or authorized operation.
