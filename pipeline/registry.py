"""Append-only, hash-chained discovery registry.

Each event stores the hash of the previous event. Appends must present the head the caller last
trusted (`expected_head`), so two writers cannot silently interleave and a rewritten history is
detected by `verify()`. The head should be stored outside the writer's control (e.g. by the
orchestrator), which is what makes the chain useful as evidence.
"""
from __future__ import annotations

import json
from pathlib import Path

from .common import canonical, sha256_bytes

GENESIS = "0" * 64
KINDS = {"candidate", "query", "note"}


class RegistryError(ValueError):
    pass


class Registry:
    def __init__(self, path: Path):
        self.path = Path(path)

    def events(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line]

    def head(self) -> str:
        events = self.events()
        return events[-1]["hash"] if events else GENESIS

    def append(self, kind: str, item_id: str, record: dict, expected_head: str) -> str:
        if kind not in KINDS:
            raise RegistryError(f"unknown kind {kind!r}")
        current = self.verify()
        if expected_head != current:
            raise RegistryError("stale or forged expected_head; reload and retry explicitly")
        body = {"seq": len(self.events()), "prev": current, "kind": kind, "id": item_id, "record": record}
        event = dict(body, hash=sha256_bytes(canonical(body)))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
        return event["hash"]

    def verify(self) -> str:
        prev = GENESIS
        for seq, event in enumerate(self.events()):
            body = {k: event[k] for k in ("seq", "prev", "kind", "id", "record")}
            if event["seq"] != seq or event["prev"] != prev or sha256_bytes(canonical(body)) != event["hash"]:
                raise RegistryError(f"registry chain broken at seq {seq}")
            prev = event["hash"]
        return prev

    def latest(self, kind: str) -> dict[str, dict]:
        """Latest record per id. Updates append; nothing is deleted."""
        out: dict[str, dict] = {}
        for event in self.events():
            if event["kind"] == kind:
                out[event["id"]] = event["record"]
        return out
