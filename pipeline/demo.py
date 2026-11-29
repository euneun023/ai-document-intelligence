"""End-to-end demo on the synthetic corpus (no network, no model calls).

    python -m pipeline.demo --run-dir /tmp/adi-demo
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .backends import make_search_backend, merge_backend
from .common import sha256_file
from .corpus import Corpus
from .registry import Registry
from .review import decide, open_queue, publish
from .runner import Budget, Job, run

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "sample_data" / "corpus.jsonl"
TARGET = "REL-1:2"
DEMO_REVIEWER_APPROVES = {"REL-1:1", "SEC-1:3"}


def build_job(run_dir: Path, budget: Budget | None = None, backends: dict | None = None) -> Job:
    corpus_sha = sha256_file(CORPUS)
    corpus = Corpus(CORPUS, corpus_sha)
    target_text = corpus.lookup([TARGET])[TARGET]
    return Job(
        target_ref=TARGET,
        run_dir=run_dir,
        assets={"corpus": corpus_sha, "pipeline": "demo-v1"},
        backends=backends or {
            "A": make_search_backend("A", ["retry", "attempt", "reviewed"]),
            "B": make_search_backend("B", ["attempt", "recovery", "review", "rollback"]),
            "C": merge_backend,
        },
        context={"corpus": corpus, "target_text": target_text},
        budget=budget or Budget(max_total_tokens=200_000),
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-dir", type=Path, required=True)
    args = ap.parse_args(argv)

    job = build_job(args.run_dir)
    state = run(job)
    print(json.dumps({"status": state["status"], "calls": state["calls"], "usage": state["usage"]}))
    if state["status"] != "REVIEW_REQUIRED":
        return 2

    registry = Registry(job.dir / "registry.jsonl")
    merge_path = Path(state["completed"]["C"]["result_path"])
    head = registry.head()
    for item in json.loads(merge_path.read_text())["review_queue"]:
        head = registry.append("candidate", item["ref"], item, expected_head=head)

    queue = job.dir / "review_queue.json"
    open_queue(merge_path, queue)
    reviewer = {"id": "reviewer-1", "role": "reviewer"}
    for ref in json.loads(queue.read_text())["items"]:
        # Scripted reviewer decisions for the demo only; a real reviewer reads the evidence for each item.
        if ref in DEMO_REVIEWER_APPROVES:
            decide(queue, ref, "approved", reviewer, note="scripted demo decision")
    published = publish(queue, job.dir / "published.json", reviewer)
    print(json.dumps({"registry_head": head[:16], "published": [p["ref"] for p in published]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
