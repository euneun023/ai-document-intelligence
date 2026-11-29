"""Bounded, literal access to a pinned document corpus.

Design points carried over from the production pilot:
- The corpus hash is checked before every lookup; a modified corpus is refused, not silently used.
- Search returns at most `MAX_PAGE` references plus explicit `total_matches`, `next_offset` and
  `query_complete`, so a caller can never mistake an unfinished page series for an exhausted query.
- Text lookup accepts a small, explicit list of references; oversize requests are rejected instead of
  being truncated.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .common import sha256_file

MAX_PAGE = 20
MAX_LOOKUP = 8


class CorpusError(ValueError):
    pass


@dataclass(frozen=True)
class Corpus:
    path: Path
    expected_sha256: str

    def _load(self) -> list[dict]:
        actual = sha256_file(self.path)
        if actual != self.expected_sha256:
            raise CorpusError(f"corpus hash mismatch: expected {self.expected_sha256[:12]}, got {actual[:12]}")
        rows = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        refs = [r["ref"] for r in rows]
        if len(refs) != len(set(refs)):
            raise CorpusError("duplicate reference in corpus")
        return rows

    def search(self, query: str, offset: int = 0, page_size: int = MAX_PAGE) -> dict:
        if not query.strip():
            raise CorpusError("empty query")
        if not 1 <= page_size <= MAX_PAGE or offset < 0:
            raise CorpusError("invalid page window")
        needle = query.casefold()
        hits = [r["ref"] for r in self._load() if needle in r["text"].casefold()]
        page = hits[offset : offset + page_size]
        next_offset = offset + len(page)
        return {
            "query": query,
            "refs": page,
            "total_matches": len(hits),
            "next_offset": next_offset if next_offset < len(hits) else None,
            "query_complete": next_offset >= len(hits),
        }

    def lookup(self, refs: list[str]) -> dict[str, str]:
        if not 1 <= len(refs) <= MAX_LOOKUP or len(set(refs)) != len(refs):
            raise CorpusError(f"lookup takes 1..{MAX_LOOKUP} distinct references")
        index = {r["ref"]: r["text"] for r in self._load()}
        missing = [ref for ref in refs if ref not in index]
        if missing:
            raise CorpusError(f"unknown references: {missing}")
        return {ref: index[ref] for ref in refs}
