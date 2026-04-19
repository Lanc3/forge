"""
Summarizer — compresses conversation history when it approaches the budget.

Pattern: opencode's Summarize() ported to Python.
Triggered by AgentLoop when history tokens > SUMMARIZE_THRESHOLD.
Produces a single summary message that replaces the entire prior history;
the session continues from there with full context budget restored.
"""

from __future__ import annotations

from agent.inference_profiles import GEMMA4_SUMMARIZER
from agent.llm_bridge import LlmBridge


SUMMARIZER_SYSTEM_PROMPT = """You are a summarizer for an agentic coding assistant.

Produce a compact but complete summary of the conversation that preserves everything needed to continue the work:
- What the user asked for (the root goal)
- Which files have been read, created, or edited (with paths)
- Key findings from reading code (important function signatures, bugs located, patterns discovered)
- What the agent has already done
- What is left to do
- Any errors encountered or open questions

Write the summary as a single block of prose. Do not use bullet lists.
Do not exceed 600 words. Be dense with information — every sentence should carry specific facts, not filler."""


SUMMARIZER_USER_PROMPT = (
    "Summarize the conversation above so I can continue the work in a fresh context. "
    "Focus on concrete file paths, edits made, and remaining tasks."
)


class Summarizer:
    def __init__(self, llm: LlmBridge) -> None:
        self.llm = llm

    def summarize(self, history: list, preserve: str | None = None) -> str:
        """
        Takes a list of Message objects (typically the PREFIX of the session
        before the protected tail) and returns a single summary string.

        `preserve` is an optional user-supplied instruction, mirroring the
        Claude Code `/compact preserve ...` workflow. When provided it's
        appended to the summarizer system prompt so the model prioritizes
        that information in its summary.

        Called synchronously from AgentLoop's run_in_executor wrapper.
        """
        if not history:
            return "No prior conversation."

        # Convert history → LLM chat format
        sys_prompt = SUMMARIZER_SYSTEM_PROMPT
        if preserve and preserve.strip():
            sys_prompt += (
                "\n\nADDITIONAL PRESERVATION INSTRUCTIONS FROM THE USER — "
                "reflect these verbatim in your summary, do not drop them:\n"
                + preserve.strip()
            )
        messages: list[dict] = [
            {"role": "system", "content": sys_prompt},
        ]

        for msg in history:
            # Import inside the function to avoid circular import
            from agent.agent_loop import Role, Message
            m: Message = msg

            if m.role == Role.USER:
                messages.append({"role": "user", "content": m.content})
            elif m.role == Role.ASSISTANT:
                content = m.content
                if m.tool_calls:
                    # Flatten tool calls into readable form for summariser
                    tc_summary = "\n".join(
                        f"[called tool {tc.get('name')} with input {tc.get('input')}]"
                        for tc in m.tool_calls
                    )
                    content = (content + "\n" + tc_summary).strip()
                messages.append({"role": "assistant", "content": content})
            elif m.role == Role.TOOL:
                for tr in m.tool_results:
                    content = tr.get("content", "")
                    if len(content) > 1500:
                        content = content[:1500] + "... [truncated for summary]"
                    prefix = "[tool result]" if not tr.get("is_error") else "[tool error]"
                    messages.append({
                        "role": "user",
                        "content": f"{prefix} {content}",
                    })

        messages.append({"role": "user", "content": SUMMARIZER_USER_PROMPT})

        try:
            response = self.llm.complete(messages, GEMMA4_SUMMARIZER)
            summary = response.get("content", "").strip()
        except Exception as e:
            return f"[Summary failed: {e}. Continuing without summarization.]"

        if not summary:
            return "[Summary was empty. Continuing with full history.]"

        # Tag the summary so the user can see what happened
        return (
            "## Summary of prior conversation\n\n"
            + summary
            + "\n\n(The conversation history above this point was compressed to save context. "
            + "Continuing from here.)"
        )
