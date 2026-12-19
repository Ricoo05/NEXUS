# Adaptive mode (`mode: "auto"`)

`POST /api/threads/{id}/messages` accepts `"mode": "auto"` in addition to `council | parallel_split | failover | single`.
NEXUS resolves it to a **concrete** mode before the run is stored, so persisted messages and `/api/models` are unchanged.
The decision is recorded in `message.routing`:

```json
{"requested": "auto", "resolved": "council", "reason": "...", "order": ["codex","claude","antigravity"],
 "profile": {"complexity": 0.55, "stakes": 0.6, "is_edit": false, "items": 0, "domains": ["backend"], "reasons": ["..."]},
 "effort_adjustments": {"claude": "xhigh"}}
```

## What it decides (all deterministic, see `nexus/adaptive.py`)
| Decision | Rule |
|---|---|
| Mode | 1 eligible provider -> `single`; 2+ enumerated edit items -> `parallel_split`; simple question -> `failover`; complex or high-stakes -> `council`. |
| Effort | Moved to the closest level the model actually allows. Explicit `provider_configs.<p>.effort` always wins. |
| Provider order | Domain fit (backend -> codex, frontend/docs -> antigravity, reasoning -> claude), then observed reliability, then your configured order. |

## Council latency and quality (auto runs only; explicit `council` keeps the old wait-for-everyone behaviour)
- Members are prepared and started in parallel.
- **Straggler cut:** once two members answered, a slower member is cut after `max(6 s, 0.5 x time-to-quorum)` and reported as
  `status: "skipped", error_code: "straggler_cut"`.
- **Consensus fast path:** if answers agree (similarity >= 0.6) the most central answer is returned without a synthesis call
  (`synthesis.skipped_synthesis = "high_consensus"`).
- **Split by fit:** `parallel_split` in auto runs assigns enumerated items by specialty (backend->codex, frontend/docs->antigravity) with balanced load.
- **Synthesis** runs at medium effort on the most reliable/fast provider; if it fails the answer closest to the group is returned
  (`synthesis.degraded = "synthesis_failed"`).
- `synthesis.consensus` = `{score, level, central, outliers, centrality}` so the UI can show how much the models agreed.
- **Hedged failover** (auto runs that resolve to `failover`): if the primary has >= 3 real successful runs and is still running after
  `max(8 s, 2.5 x its average)`, the next provider starts in parallel. First good answer wins; the loser is cancelled and reported as
  `skipped / hedge_lost`; `synthesis.hedged = true`. It never triggers without real timing history, so no quota is spent on guesses.
  New SSE event: `hedge_started {from, to, after_ms}` (consumers that do not know it can ignore it).
- **Provisional answer:** the first successful member's answer is emitted immediately as the `provisional_answer` event
  `{provider, text, basis}` so a UI can show a draft at time-to-first-member while the synthesis finishes. It is superseded by
  `synthesis_done`. Explicit `council` runs do not emit it.
- **Cleanup guarantee:** cut/hedge-lost workers are joined (max 10 s) before `message_done`, so their ACL grants and process trees are
  gone when the run is reported complete.
- **Agreement score** is the cosine similarity of content-word counts, calibrated on real NEXUS council answers: short factual answers
  that agree scored 0.50-0.67, long answers on the same topic 0.21-0.35 (the earlier word-overlap metric scored these 0.04-0.31).
  Levels: high >= 0.5, moderate >= 0.3, low below. The fast path (>= 0.6) therefore only fires for short, near-identical answers.
- Project context is cached for 30 s per project.

Telemetry (runs, ok, rolling duration) is process-local and comes only from real outcomes; simulated runs never update it.
