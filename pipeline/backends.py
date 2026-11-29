"""Deterministic stand-ins for the model-backed stages.

Stages A and B stand for two independent search runs and stage C for a merge pass. They are plain
keyword functions unrelated to the real search or merge logic, so the orchestration (checkpoints, budgets,
resume, review gate) can be tested without any paid or external call. Token usage is estimated
from text length purely to exercise the budget logic.
"""
from __future__ import annotations

from .corpus import Corpus


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _search_queries(corpus: Corpus, queries: list[str], target_ref: str) -> tuple[list[dict], list[dict]]:
    query_records, candidates = [], {}
    for query in queries:
        offset, refs = 0, []
        while True:  # page until the query is reported complete
            page = corpus.search(query, offset=offset, page_size=5)
            refs.extend(page["refs"])
            if page["query_complete"]:
                break
            offset = page["next_offset"]
        query_records.append({"query": query, "hits": len(refs)})  # zero-hit queries are kept
        for ref in refs:
            if ref != target_ref:
                candidates.setdefault(ref, {"ref": ref, "queries": []})["queries"].append(query)
    return query_records, sorted(candidates.values(), key=lambda c: c["ref"])


def make_search_backend(name: str, queries: list[str]):
    def backend(ctx: dict) -> dict:
        corpus: Corpus = ctx["corpus"]
        query_records, candidates = _search_queries(corpus, queries, ctx["target_ref"])
        prompt_like = ctx["target_text"] + " ".join(queries)
        return {
            "status": "PASS",
            "usage": {"input_tokens": _estimate_tokens(prompt_like) * 50, "output_tokens": 40 * len(candidates) + 20},
            "content": {"stage": name, "queries": query_records, "candidates": candidates},
        }

    backend.__name__ = f"search_{name}"
    return backend


def merge_backend(ctx: dict) -> dict:
    """Stage C: merge independent A/B results with provenance; never approves anything."""
    a = {c["ref"]: c for c in ctx["previous"]["A"]["candidates"]}
    b = {c["ref"]: c for c in ctx["previous"]["B"]["candidates"]}
    merged = []
    for ref in sorted(set(a) | set(b)):
        sources = [s for s, table in (("A", a), ("B", b)) if ref in table]
        merged.append({
            "ref": ref,
            "sources": sources,
            "agreement": "both" if len(sources) == 2 else "single",
            "queries": sorted({*a.get(ref, {}).get("queries", []), *b.get(ref, {}).get("queries", [])}),
            "review_status": "proposed",  # a human reviewer decides; C cannot approve
        })
    return {
        "status": "PASS",
        "usage": {"input_tokens": 30 * (len(a) + len(b)) + 200, "output_tokens": 30 * len(merged) + 20},
        "content": {"stage": "C", "review_queue": merged,
                    "summary": {"from_A": len(a), "from_B": len(b), "merged": len(merged),
                                "agreed": sum(m["agreement"] == "both" for m in merged)}},
    }
