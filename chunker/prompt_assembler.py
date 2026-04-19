"""
PromptAssembler — builds the final system prompt each turn.

Composition (within the 8K system + memory budget):
  1. Mode-specific system prompt (agent / plan / ask)
  2. Project rules (AGENTS.md + .cursor/rules)
  3. Active MemPalace memories
  4. Available skills (name + one-line description)
  5. Retrieved code chunks (top-K, relevance-scored, ~32K budget)
  6. Tool definitions (injected by LlmBridge)

Budget:
  system + memories + rules + skills: 8000 tokens
  history:                            24000 tokens (AgentLoop)
  chunks:                             32000 tokens
"""

from __future__ import annotations

import re
from pathlib import Path

from chunker.chunker import ChunkStore, FileIndexer
from chunker.relevance_scorer import RelevanceScorer
from agent.modes import Mode, system_prompt_for
from agent.rules_loader import load_rules
from agent.skills import discover_skills
from agent.agents_loader import discover_agents
from api.settings_store import load_settings


_PATH_IN_QUERY = re.compile(r"[`']?([a-zA-Z0-9_\-./\\]+\.[a-zA-Z0-9]+)[`']?")


class PromptAssembler:
    SYSTEM_BUDGET_TOKENS = 8_000
    CHUNK_BUDGET_TOKENS  = 32_000

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)
        db_dir = self.project_root / ".forge"
        db_dir.mkdir(parents=True, exist_ok=True)
        self.store    = ChunkStore(db_dir / "chunks.db")
        self.indexer  = FileIndexer(self.project_root, self.store)
        self.scorer   = RelevanceScorer(self.store)
        self._indexed = False

    async def build(self, user_message: str, session) -> str:
        if not self._indexed:
            self.indexer.index_all()
            self.scorer.rebuild()
            self._indexed = True

        settings = load_settings(self.project_root)
        mode: Mode = getattr(session, "mode", Mode.AGENT)

        parts: list[str] = [system_prompt_for(mode).strip()]

        # Rules
        rules_set = load_rules(self.project_root)
        for r in rules_set.rules:
            r.enabled = settings.rule_toggles.get(r.path, True)
        rules_text = rules_set.active_text()
        if rules_text:
            parts.append(rules_text)

        # Memories
        memories = self._load_memories(session)
        if memories:
            parts.append("## Codebase facts (remembered across sessions)")
            parts.append(memories)

        # Skills
        skills_set = discover_skills(
            project_root=self.project_root,
            extra_roots=[Path(p) for p in settings.extra_skill_roots],
            user_toggles=settings.skill_toggles,
        )
        skills_addendum = skills_set.system_addendum()
        if skills_addendum:
            parts.append(skills_addendum)

        # Named sub-agent personas (optional, loaded from .forge/agents/).
        try:
            agents_set = discover_agents(
                project_root=self.project_root,
                toggles=getattr(settings, "agent_toggles", {}) or {},
            )
            agents_addendum = agents_set.system_addendum()
            if agents_addendum:
                parts.append(agents_addendum)
        except Exception:
            # Never let an agents-catalog failure crash the prompt build.
            pass

        # Todos (session-local, visible to agent so it can maintain state)
        todos = getattr(session, "todos", []) or []
        if todos:
            lines = ["## Current session todos"]
            for t in todos:
                tick = {"pending": " ", "in_progress": "~", "completed": "x",
                        "cancelled": "-"}.get(t.status, " ")
                lines.append(f"- [{tick}] {t.content}")
            parts.append("\n".join(lines))

        # Retrieved code chunks — budget-controlled + mode-gated.
        explicit_paths = _PATH_IN_QUERY.findall(user_message)
        scored = self._retrieve_chunks(
            user_message=user_message,
            explicit_paths=explicit_paths,
            settings=settings,
        )
        if scored:
            parts.append("## Retrieved code context")
            parts.append(
                f"The following {len(scored)} chunks were selected from the codebase "
                "as most relevant to the current request. Read files directly with the "
                "view tool if you need more context than what's shown here.\n"
            )
            for sc in scored:
                c = sc.chunk
                parts.append(
                    f"### {c.path}:{c.start_line}-{c.end_line} "
                    f"(score {sc.score:.2f})\n```\n{c.content}\n```"
                )

        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # Retrieval orchestration (Phase C of agent-context-control plan)
    # ------------------------------------------------------------------

    def _effective_chunk_budget(self, settings) -> int:
        """
        Resolve the chunk token budget from settings, falling back to the
        class default so existing projects keep today's behavior.
        """
        override = int(getattr(settings, "chunk_budget_tokens", 0) or 0)
        return override if override > 0 else self.CHUNK_BUDGET_TOKENS

    def _retrieve_chunks(self, user_message: str, explicit_paths, settings):
        """
        Implements retrieval_mode = off | minimal | balanced | full.

          off      — zero code chunks injected (system prompt + rules only).
          minimal  — only chunks from files explicitly referenced in the
                     message (no global TF-IDF). Useful for narrow "read
                     src/x.py" queries where broad retrieval just wastes
                     context.
          balanced — path-scoped chunks first (up to ~60% of budget), then
                     fill the remainder with global TF-IDF scoring. This is
                     what a Cursor-style interaction typically wants.
          full     — current behavior; pure TF-IDF scoring across the whole
                     codebase with path-boosts for explicit mentions.
        """
        mode = getattr(settings, "retrieval_mode", "full") or "full"
        budget = self._effective_chunk_budget(settings)

        if mode == "off" or budget <= 0:
            return []

        if mode == "minimal":
            if not explicit_paths:
                # No explicit path in a minimal query → return nothing rather
                # than silently falling back to a 32k TF-IDF dump. The model
                # still has view/glob/grep to pull whatever it needs.
                return []
            return self.scorer.score_paths_only(explicit_paths, budget)

        if mode == "balanced":
            if explicit_paths:
                path_budget = max(1, int(budget * 0.6))
                path_scored = self.scorer.score_paths_only(explicit_paths, path_budget)
                spent = sum(sc.chunk.token_count for sc in path_scored)
                remaining = max(0, budget - spent)
                if remaining <= 0:
                    return path_scored
                global_scored = self.scorer.score(
                    query=user_message,
                    token_budget=remaining,
                    explicit_paths=explicit_paths,
                )
                seen_ids = {sc.chunk.chunk_id for sc in path_scored}
                merged = list(path_scored) + [
                    sc for sc in global_scored if sc.chunk.chunk_id not in seen_ids
                ]
                return merged
            # No explicit path: shrink the budget to keep balanced mode honest.
            reduced = max(1, int(budget * 0.5))
            return self.scorer.score(
                query=user_message,
                token_budget=reduced,
                explicit_paths=(),
            )

        # full (default)
        return self.scorer.score(
            query=user_message,
            token_budget=budget,
            explicit_paths=explicit_paths,
        )

    def _load_memories(self, session) -> str:
        try:
            from memory.memory_store import get_memory_store
            store = get_memory_store(self.project_root)
            memories = store.all_facts()
            if not memories:
                return ""
            return "\n".join(f"- {m.key}: {m.value}" for m in memories)
        except Exception:
            return ""

    def reindex_file(self, abs_path: Path) -> None:
        try:
            self.indexer.index_file(abs_path)
            self.scorer.mark_stale()
        except Exception:
            pass

    def context_budget_breakdown(self, session) -> dict[str, int]:
        """Approximate token counts for the UI's ctx bar."""
        from agent.agent_loop import AgentLoop
        return {
            "system_budget":   self.SYSTEM_BUDGET_TOKENS,
            "chunk_budget":    self.CHUNK_BUDGET_TOKENS,
            "history_budget":  AgentLoop.HISTORY_TOKEN_BUDGET,
            "context_window":  session_n_ctx(),
        }


def session_n_ctx() -> int:
    import os
    return int(os.environ.get("FORGE_N_CTX", "65536"))
