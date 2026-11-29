"""Human-in-the-loop review and publication.

Item states: proposed → approved | rejected → (approved items) published
Only a `reviewer` may approve, reject or publish; an `editor` may annotate. Every decision carries
the actor identity; a decision without one is invalid. Publication copies approved items only.
"""
from __future__ import annotations

from pathlib import Path

from .common import atomic_write_json, read_json

ROLES = {"editor", "reviewer"}
TRANSITIONS = {"proposed": {"approved", "rejected"}, "approved": {"published", "rejected"},
               "rejected": {"approved"}, "published": set()}


class ReviewError(PermissionError):
    pass


def _require(actor: dict, role: str) -> None:
    if not actor.get("id") or actor.get("role") not in ROLES:
        raise ReviewError("decision requires an identified editor/reviewer")
    if role == "reviewer" and actor["role"] != "reviewer":
        raise ReviewError("reviewer role required")


def open_queue(merge_result_path: Path, queue_path: Path) -> dict:
    merged = read_json(merge_result_path)
    queue = {"items": {i["ref"]: dict(i, decisions=[]) for i in merged["review_queue"]}}
    atomic_write_json(queue_path, queue)
    return queue


def decide(queue_path: Path, ref: str, new_status: str, actor: dict, note: str = "") -> dict:
    _require(actor, "reviewer")
    queue = read_json(queue_path)
    item = queue["items"][ref]
    if new_status not in TRANSITIONS[item["review_status"]]:
        raise ReviewError(f"illegal transition {item['review_status']} → {new_status}")
    item["decisions"].append({"from": item["review_status"], "to": new_status, "by": actor["id"], "note": note})
    item["review_status"] = new_status
    atomic_write_json(queue_path, queue)
    return item


def annotate(queue_path: Path, ref: str, actor: dict, note: str) -> dict:
    _require(actor, "editor")
    queue = read_json(queue_path)
    queue["items"][ref].setdefault("notes", []).append({"by": actor["id"], "note": note})
    atomic_write_json(queue_path, queue)
    return queue["items"][ref]


def publish(queue_path: Path, published_path: Path, actor: dict) -> list[dict]:
    _require(actor, "reviewer")
    queue = read_json(queue_path)
    out = []
    for ref, item in sorted(queue["items"].items()):
        if item["review_status"] == "approved":
            decide(queue_path, ref, "published", actor)
            out.append({"ref": ref, "sources": item["sources"], "approved_by": item["decisions"][-1]["by"]})
    atomic_write_json(published_path, {"relations": out})
    return out
