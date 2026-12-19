"""Deterministic local orchestration benchmark (zero model calls, zero paid API usage).

Measures actual SQLite WAL persistence, deterministic DAG decomposition, scheduling,
and failover transition overhead on this machine. Explicitly labeled simulated.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time

from .adapters import SimulatedAdapter
from .coordinator import Coordinator
from .failover import FailoverController


def run_benchmark(prompt_count: int = 20) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="nexus-bench-") as tmp:
        db = Path(tmp) / "bench.sqlite3"
        codex = SimulatedAdapter("codex", mode="success")
        agy = SimulatedAdapter("antigravity", mode="success")
        coord = Coordinator(db, simulated_adapters={"codex": codex, "antigravity": agy})
        coord.refresh_providers()

        t0 = time.perf_counter()
        for idx in range(prompt_count):
            coord.submit_master_prompt("bench", f"Feature slice {idx}: implement API and UI")
        plan_ms = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        steps = 0
        while steps < prompt_count * 4:
            out = coord.run_simulated_step()
            if not out:
                break
            steps += 1
        sched_ms = (time.perf_counter() - t1) * 1000.0

        # Measure failover + recovery latency.
        fc = FailoverController(coord.store)
        coord.store.add_task("failover-bench", "codex", "Failover probe task", [], allowed_paths=["api"])
        tf0 = time.perf_counter()
        fc.record_outage("codex", state="quota_exhausted", reason="benchmark simulated outage")
        fc.attempt_recovery("codex", healthy=True, force=True)
        fc.attempt_recovery("codex", healthy=True, force=True)
        failover_ms = (time.perf_counter() - tf0) * 1000.0

        analytics = coord.analytics()
        return {
            "simulated": True,
            "model_calls": 0,
            "prompts": prompt_count,
            "tasks_created": analytics["total_tasks"],
            "scheduler_steps": steps,
            "plan_persist_ms": round(plan_ms, 2),
            "schedule_execute_ms": round(sched_ms, 2),
            "failover_recover_ms": round(failover_ms, 2),
            "note": "Measures local orchestration overhead only; does not estimate provider inference speed or token savings.",
        }


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))
