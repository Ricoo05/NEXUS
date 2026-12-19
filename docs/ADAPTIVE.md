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

## Persisted provider history

Real (non-simulated) run outcomes are saved per provider in the `provider_telemetry` table (`runs`, `ok`, `avg_ms`) and loaded when
the orchestrator starts. Reliability ranking, hedged failover (needs >= 3 real runs) and synthesizer choice therefore work from the
first request after an app restart. Counts are halved once `runs` passes 60 so recent behaviour keeps dominating. Skipped and
cancelled members are never counted. A failing save or a corrupt table never affects a run.

## Fresh chat per topic

Setting `fresh_chat_per_topic` (default **on**, `PUT /api/v1/settings`). When on, every new message in a thread is compared with the
thread's last three finished turns (prompt + answer) by `adaptive.detect_topic_shift`:

- different project, or a lexical similarity below `TOPIC_SHIFT_BELOW` (0.04) to the recent conversation -> **new topic**. Generic
  instruction verbs (explain, compare, write, fix, ...) are ignored when measuring overlap;
- never split: short messages (< 6 words), follow-up openers ("and", "also", "what about", "continue", ...) and prompts that
  point back at earlier turns ("that trade-off", "those steps", "the files you inspected above", "item 2", "as we discussed").
  Question words such as "why" are NOT follow-up openers: "Why does my SVG ..." is a new topic.
- the detector is deliberately conservative: a wrongly kept thread costs a few tokens, a wrongly split one loses context.
- after a topic change, later follow-ups only ever see the turns from the latest new-topic turn onwards, so the old topic cannot
  come back through the history.

Calibration: replayed on 26 probes of real threads (13 follow-ups, 13 new topics). First version 17/26 (6 false splits on prompts
with back-references, 3 misses on prompts starting with "Why"); this version 26/26. Caveat: the fixes were tuned on those same
cases, the margin to the threshold is thin (highest genuine new-topic score 0.029, threshold 0.04) and the sample is small, so
treat it as a measured starting point, not a guarantee. Report false splits / misses to tune it further.

On a new topic the message runs **without the old history** (faster, cheaper, unbiased), is stored with
`topic: {shift, score, reason, fresh_context}` and the `POST /api/threads/{id}/messages` response carries `new_thread_suggested: true`
so a UI can move the conversation into a new thread. Send `"keep_context": true` to override a single message.

`POST /api/threads/{id}/topic-check {"prompt": "...", "project_id": "..."}` -> `{shift, score, reason, enabled, project_id}` lets a UI
ask *before* sending (and open a fresh thread itself). `enabled` reports the setting.

## Loopback hardening and cleanup honesty

- `nexus/localguard.py` (outermost middleware): rejects a foreign `Host` header (DNS rebinding) with 400, a cross-site `Origin` on
  POST/PUT/PATCH/DELETE with 403 (loopback and Tauri origins pass), and request bodies over 1 MiB (declared or chunked) with 413.
- `topic-check` validates prompt length and `project_id` type/length.
- If a cancelled worker is still running after the 10 s join (`JOIN_CUT_TIMEOUT_S`), the message is saved with
  `cleanup: {status: "incomplete", pending_workers: n}`, a `cleanup_incomplete` event is emitted, and live runs in that project are
  refused with `409 cleanup_pending` until the worker exits (the quarantine lifts itself). Simulated runs are never blocked.
  Killing the leftover process tree itself is the isolation layer's job (`nexus/isolation.py`).
- A worker whose teardown FAILS (the runner raises `PermissionError` / `TimeoutError` / another `OSError`, returns `cleanup_failed`-style
  codes, or any worker that was already cut raises) is never muted as an ordinary cut. The message gets
  `cleanup: {status: "failed", failures: [...]}`, a `cleanup_failed` event is emitted, and the project refuses live runs with
  `409 cleanup_failed` until an operator verifies access is revoked and calls `POST /api/v1/quarantine/clear {"project_id": ...}`
  (audited). `GET /api/v1/quarantine` lists failed and still-pending projects. Simulated runs never trigger or hit the quarantine.
