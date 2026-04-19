"""
RelevanceScorer — TF-IDF based chunk scoring.

No external ML dependencies. Runs on CPU in milliseconds.
Scores each chunk against the current user query and recent conversation
context. Returns top-K chunks fitting within a token budget.

Strategy:
  1. Tokenize query + recent user/assistant messages
  2. Compute TF-IDF scores over all chunks
  3. Boost chunks from files explicitly mentioned in the query
  4. Boost chunks that match identifier tokens (CamelCase, snake_case)
  5. Return chunks sorted by score, truncated to token budget
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from chunker.chunker import Chunk, ChunkStore


# ---------------------------------------------------------------------------
# Tokenization
# ---------------------------------------------------------------------------

# Splits code into meaningful tokens: identifiers, numbers, string literals
_CODE_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")

# Splits CamelCase and snake_case into sub-tokens so AuthService matches auth + service
_CAMEL_SPLIT = re.compile(r"(?<=[a-z])(?=[A-Z])|_")

# Common English stopwords that add noise to TF-IDF
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
    "has", "have", "i", "in", "is", "it", "its", "of", "on", "that",
    "the", "to", "was", "were", "will", "with", "you", "your", "this",
    "can", "do", "if", "or", "so", "we", "but", "not", "my", "me",
}


def tokenize(text: str) -> list[str]:
    """Extract lowercase tokens from code or natural language."""
    raw = _CODE_TOKEN.findall(text)
    out: list[str] = []
    for tok in raw:
        # Split CamelCase / snake_case into sub-tokens
        parts = _CAMEL_SPLIT.split(tok)
        for p in parts:
            p = p.lower()
            if len(p) >= 2 and p not in _STOPWORDS:
                out.append(p)
        # Also keep the original lowercase form
        full = tok.lower()
        if len(full) >= 2 and full not in _STOPWORDS and full not in parts:
            out.append(full)
    return out


# ---------------------------------------------------------------------------
# Score result
# ---------------------------------------------------------------------------

@dataclass
class ScoredChunk:
    chunk: Chunk
    score: float


# ---------------------------------------------------------------------------
# RelevanceScorer
# ---------------------------------------------------------------------------

class RelevanceScorer:
    """
    Builds a TF-IDF index over all chunks in a ChunkStore, then scores
    chunks against a query string.
    """

    def __init__(self, store: ChunkStore) -> None:
        self.store = store
        self._doc_freq: Counter[str]   = Counter()
        self._chunk_tokens: dict[str, Counter[str]] = {}
        self._chunks: dict[str, Chunk] = {}
        self._total_docs: int = 0
        self._stale: bool = True

    def rebuild(self) -> None:
        """Recompute the TF-IDF index. Call after indexing changes."""
        self._doc_freq.clear()
        self._chunk_tokens.clear()
        self._chunks.clear()

        for chunk in self.store.all_chunks():
            tokens = tokenize(chunk.content)
            tf     = Counter(tokens)
            self._chunk_tokens[chunk.chunk_id] = tf
            self._chunks[chunk.chunk_id]       = chunk
            for tok in set(tokens):
                self._doc_freq[tok] += 1

        self._total_docs = len(self._chunks)
        self._stale = False

    def score_paths_only(
        self,
        paths: Iterable[str],
        token_budget: int,
    ) -> list[ScoredChunk]:
        """
        Return every chunk belonging to one of the given paths, sorted by
        start_line, truncated to token_budget. Used by retrieval modes where
        the user names a file explicitly: we want to ground in that file's
        content without the TF-IDF pass pulling in unrelated globals.
        """
        if self._stale:
            self.rebuild()
        if self._total_docs == 0 or not paths:
            return []

        wanted = {self._normalize_path(p) for p in paths}
        if not wanted:
            return []

        matched: list[ScoredChunk] = []
        for chunk in self._chunks.values():
            if chunk.path in wanted or any(chunk.path.endswith("/" + w) or chunk.path == w for w in wanted):
                matched.append(ScoredChunk(chunk=chunk, score=1.0))

        # Deterministic order: path asc, then start_line asc.
        matched.sort(key=lambda s: (s.chunk.path, s.chunk.start_line))

        kept: list[ScoredChunk] = []
        spent = 0
        for sc in matched:
            if spent + sc.chunk.token_count > token_budget:
                continue
            kept.append(sc)
            spent += sc.chunk.token_count
            if spent >= token_budget:
                break
        return kept

    def score(
        self,
        query: str,
        token_budget: int,
        explicit_paths: Iterable[str] = (),
    ) -> list[ScoredChunk]:
        """
        Returns chunks sorted by score (highest first), truncated so
        total token_count stays within token_budget.
        """
        if self._stale:
            self.rebuild()
        if self._total_docs == 0:
            return []

        query_tokens = tokenize(query)
        if not query_tokens:
            return []

        query_tf = Counter(query_tokens)
        explicit_set = {self._normalize_path(p) for p in explicit_paths}

        scored: list[ScoredChunk] = []
        for chunk_id, chunk in self._chunks.items():
            doc_tf = self._chunk_tokens[chunk_id]
            if not doc_tf:
                continue

            score = self._cosine_tfidf(query_tf, doc_tf)

            # Boost: file explicitly mentioned in the query
            if chunk.path in explicit_set:
                score *= 3.0

            # Boost: rare identifier match (e.g. user says "AuthService")
            for token in query_tokens:
                if token in doc_tf and self._doc_freq.get(token, 0) <= 5:
                    score *= 1.4

            if score > 0:
                scored.append(ScoredChunk(chunk=chunk, score=score))

        scored.sort(key=lambda s: s.score, reverse=True)

        # Truncate by token budget
        kept: list[ScoredChunk] = []
        spent = 0
        for sc in scored:
            if spent + sc.chunk.token_count > token_budget:
                continue
            kept.append(sc)
            spent += sc.chunk.token_count
            if spent >= token_budget:
                break

        return kept

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _cosine_tfidf(self, q_tf: Counter[str], d_tf: Counter[str]) -> float:
        dot = 0.0
        for tok, qc in q_tf.items():
            dc = d_tf.get(tok, 0)
            if dc == 0:
                continue
            df  = self._doc_freq.get(tok, 1)
            idf = math.log((self._total_docs + 1) / (df + 1)) + 1.0
            dot += (qc * idf) * (dc * idf)
        if dot == 0:
            return 0.0

        q_norm = math.sqrt(sum(
            (c * (math.log((self._total_docs + 1) / (self._doc_freq.get(t, 1) + 1)) + 1.0)) ** 2
            for t, c in q_tf.items()
        ))
        d_norm = math.sqrt(sum(
            (c * (math.log((self._total_docs + 1) / (self._doc_freq.get(t, 1) + 1)) + 1.0)) ** 2
            for t, c in d_tf.items()
        ))
        if q_norm == 0 or d_norm == 0:
            return 0.0
        return dot / (q_norm * d_norm)

    def _normalize_path(self, p: str) -> str:
        return p.replace("\\", "/").strip()

    def mark_stale(self) -> None:
        self._stale = True
