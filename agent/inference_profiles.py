"""
Inference profiles for the agentic harness.
Ported from the Gemma4 example's inference_profiles.py and extended
with agent-specific roles.
"""

from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class InferenceProfile:
    temperature:       float
    top_p:             float
    top_k:             int
    repeat_penalty:    float
    frequency_penalty: float
    max_tokens:        int


# Reused from Gemma4 example
GEMMA4_GENERAL    = InferenceProfile(1.00, 0.95, 64, 1.10, 0.00, 4096)
GEMMA4_JSON_STRICT = InferenceProfile(0.35, 0.90, 40, 1.05, 0.00, 4096)
GEMMA4_SUMMARY    = InferenceProfile(0.45, 0.90, 50, 1.10, 0.02,  512)

# New agent roles.
#
# GEMMA4_CODER drives the main agent loop, which means every tool call
# travels through this profile. Q4 Gemma-4 is reliably bad at emitting
# strict JSON at temperature >= 0.5 — it drifts into its own half-remembered
# formats like "<|tool_call>call:write{...}<tool_call|>" with "<|"|>" as
# string delimiters, which our parser now tolerates but ideally never
# sees. Keeping temperature low and top_k tight makes it stick to the
# canonical <tool_call>{"name":...}</tool_call> form the system prompt
# demands. Creative prose is fine to sacrifice here: the model is writing
# code and calling tools, not poetry.
GEMMA4_CODER = InferenceProfile(
    temperature=0.35,
    top_p=0.88,
    top_k=40,
    repeat_penalty=1.08,
    frequency_penalty=0.03,
    max_tokens=8192,
)

GEMMA4_PLANNER = InferenceProfile(
    temperature=0.45,
    top_p=0.90,
    top_k=50,
    repeat_penalty=1.08,
    frequency_penalty=0.03,
    max_tokens=2048,
)

GEMMA4_SUMMARIZER = InferenceProfile(
    temperature=0.40,
    top_p=0.90,
    top_k=50,
    repeat_penalty=1.10,
    frequency_penalty=0.02,
    max_tokens=1024,
)

GEMMA4_MEMORY_WRITE = InferenceProfile(
    temperature=0.30,
    top_p=0.88,
    top_k=40,
    repeat_penalty=1.05,
    frequency_penalty=0.00,
    max_tokens=512,
)

GEMMA4_SUB_AGENT = InferenceProfile(
    temperature=0.35,
    top_p=0.88,
    top_k=40,
    repeat_penalty=1.08,
    frequency_penalty=0.03,
    max_tokens=4096,
)
