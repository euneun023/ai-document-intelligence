"""Checkpointed A → B → C orchestration with at-most-once stage invocation.

Job states
    RUNNING          stages in progress (resumable)
    HOLD             stopped for a human: uncertain attempt, budget cap, backend exception, tampered checkpoint
    ERROR            a backend reported a definite failure
    REVIEW_REQUIRED  A, B and C finished; nothing is published until a reviewer decides (see review.py)

Key rules (mirrors the production pilot runner):
1. Inputs (prompt/config/corpus) are pinned by hash. A changed input never reuses an old run directory.
2. Before invoking a stage, the attempt is durably recorded. If the process dies after that point,
   the next run cannot tell whether the (possibly paid) call happened, so it HOLDs instead of
   calling again. Retrying is an explicit, recorded operator decision (`recover`).
3. Completed stages are skipped on resume only if their stored result still matches its hash.
4. Token and cost caps are checked per stage; exceeding one HOLDs before the next stage runs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .common import atomic_write_json, read_json, sha256_file

STAGES = ("A", "B", "C")
TERMINAL = {"HOLD", "ERROR", "REVIEW_REQUIRED"}


@dataclass
class Budget:
    max_total_tokens: int | None = None
    max_cost_usd: float | None = None
    usd_per_million_input: float = 0.0
    usd_per_million_output: float = 0.0

    def cost(self, usage: dict) -> float:
        return (usage["input_tokens"] * self.usd_per_million_input
                + usage["output_tokens"] * self.usd_per_million_output) / 1_000_000


@dataclass
class Job:
    target_ref: str
    run_dir: Path
    assets: dict          # {"corpus": sha, "config": sha, ...} pinned inputs
    backends: dict[str, Callable[[dict], dict]]
    context: dict = field(default_factory=dict)
    budget: Budget = field(default_factory=Budget)

    @property
    def dir(self) -> Path:
        return Path(self.run_dir) / self.target_ref.replace(":", "_")

    @property
    def manifest(self) -> Path:
        return self.dir / "manifest.json"


def _new_state(job: Job) -> dict:
    return {"target_ref": job.target_ref, "assets": job.assets, "status": "RUNNING",
            "completed": {}, "attempts": {}, "calls": 0,
            "usage": {"input_tokens": 0, "output_tokens": 0}, "cost_usd": 0.0, "history": []}


def _hold(job: Job, state: dict, reason: str) -> dict:
    state["status"] = "HOLD"
    state["reason"] = reason
    state["history"].append({"event": "HOLD", "reason": reason})
    atomic_write_json(job.manifest, state)
    return state


def load_state(job: Job) -> dict:
    if not job.manifest.exists():
        state = _new_state(job)
        atomic_write_json(job.manifest, state)
        return state
    state = read_json(job.manifest)
    if state["target_ref"] != job.target_ref:
        raise ValueError("run directory belongs to another target")
    if state["assets"] != job.assets:
        raise ValueError("pinned inputs changed; keep the old run and start a new run directory")
    return state


def run(job: Job) -> dict:
    state = load_state(job)
    if state["status"] in TERMINAL:
        return state

    for stage in STAGES:
        done = state["completed"].get(stage)
        if done:
            path = Path(done["result_path"])
            if not path.is_file() or sha256_file(path) != done["result_sha256"]:
                return _hold(job, state, f"checkpoint for stage {stage} is missing or modified")
            continue

        if state["attempts"].get(stage, 0) > 0:
            return _hold(job, state, f"stage {stage} has an attempt with unknown outcome; explicit recovery required")

        # Durable intent BEFORE the call: a crash after this line must not lead to a silent second call.
        state["attempts"][stage] = 1
        atomic_write_json(job.manifest, state)

        previous = {k: read_json(Path(v["result_path"])) for k, v in state["completed"].items()}
        ctx = dict(job.context, stage=stage, target_ref=job.target_ref, previous=previous)
        try:
            outcome = job.backends[stage](ctx)
        except Exception as exc:  # outcome unknown → never auto-retry
            state["usage_uncertain"] = True
            return _hold(job, state, f"stage {stage} raised {type(exc).__name__}: {exc}")

        usage = outcome["usage"]
        stage_cost = job.budget.cost(usage)
        result_path = job.dir / stage / "result.json"
        atomic_write_json(result_path, outcome["content"])
        state["completed"][stage] = {"status": outcome["status"], "result_path": str(result_path),
                                     "result_sha256": sha256_file(result_path), "usage": usage,
                                     "cost_usd": stage_cost}
        state["calls"] += 1
        for key in state["usage"]:
            state["usage"][key] += usage[key]
        state["cost_usd"] += stage_cost
        state["history"].append({"event": "STAGE_DONE", "stage": stage, "status": outcome["status"]})
        atomic_write_json(job.manifest, state)

        if outcome["status"] == "ERROR":
            state["status"] = "ERROR"
            atomic_write_json(job.manifest, state)
            return state
        if outcome["status"] != "PASS":
            return _hold(job, state, f"stage {stage} returned {outcome['status']}")

        total = state["usage"]["input_tokens"] + state["usage"]["output_tokens"]
        if job.budget.max_total_tokens is not None and total > job.budget.max_total_tokens:
            return _hold(job, state, f"token budget exceeded after stage {stage} ({total})")
        if job.budget.max_cost_usd is not None and state["cost_usd"] > job.budget.max_cost_usd:
            return _hold(job, state, f"cost budget exceeded after stage {stage}")

    state["status"] = "REVIEW_REQUIRED"
    state["history"].append({"event": "REVIEW_REQUIRED"})
    atomic_write_json(job.manifest, state)
    return state


def recover(job: Job, stage: str, operator: str, known_failed_without_side_effects: bool) -> dict:
    """Operator-recorded decision to allow one more attempt of a held stage."""
    state = load_state(job)
    if state["status"] != "HOLD":
        raise ValueError("only HOLD jobs can be recovered")
    if not operator:
        raise ValueError("recovery requires an operator identity")
    if not known_failed_without_side_effects:
        raise ValueError("outcome still uncertain; keep HOLD and investigate (e.g. provider usage logs)")
    state["attempts"].pop(stage, None)
    state["completed"].pop(stage, None)
    state["status"] = "RUNNING"
    state.pop("reason", None)
    state["history"].append({"event": "RECOVER", "stage": stage, "operator": operator})
    atomic_write_json(job.manifest, state)
    return state
