from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class InferenceProfile:
    temperature: float
    top_p: float
    top_k: int
    repeat_penalty: float
    frequency_penalty: float
    max_tokens: int


GEMMA4_GENERAL = InferenceProfile(1.0, 0.95, 64, 1.1, 0.0, 4096)
GEMMA4_ANALYST = InferenceProfile(0.55, 0.90, 64, 1.10, 0.05, 6144)
# Slightly conservative sampling for tighter, less florid news prose.
GEMMA4_WRITER = InferenceProfile(0.58, 0.90, 64, 1.12, 0.05, 8192)
GEMMA4_REVISER = InferenceProfile(0.52, 0.90, 64, 1.10, 0.04, 8192)
GEMMA4_RESEARCH = InferenceProfile(0.7, 0.95, 64, 1.12, 0.05, 8192)
GEMMA4_STRUCTURED = InferenceProfile(0.5, 0.90, 64, 1.08, 0.05, 2048)
GEMMA4_JSON_STRICT = InferenceProfile(0.35, 0.90, 40, 1.05, 0.0, 4096)
GEMMA4_CRITIC = InferenceProfile(0.25, 0.85, 32, 1.05, 0.0, 3072)
GEMMA4_SEO = InferenceProfile(0.35, 0.90, 40, 1.05, 0.0, 512)
GEMMA4_SUMMARY = InferenceProfile(0.45, 0.90, 50, 1.10, 0.02, 512)
GEMMA4_CLAIM_MAP = InferenceProfile(0.35, 0.90, 40, 1.05, 0.0, 4096)
