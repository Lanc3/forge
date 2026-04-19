# Agent Coordination Rules

1. **Vertical Delegation**: Leadership agents delegate to department leads, who
   delegate to specialists. Never skip a tier for complex decisions.
2. **Horizontal Consultation**: Agents at the same tier may consult each other
   but must not make binding decisions outside their domain.
3. **Conflict Resolution**: When two agents disagree, escalate to the shared
   parent. If no shared parent, escalate to `creative-director` for design
   conflicts or `technical-director` for technical conflicts.
4. **Change Propagation**: When a design change affects multiple domains, the
   `producer` agent coordinates the propagation.
5. **No Unilateral Cross-Domain Changes**: An agent must never modify files
   outside its designated directories without explicit delegation.

## Model Tier Assignment

Cursor lets the user choose the model per session (Auto, or any of the Claude /
GPT / Composer / Kimi options shown in the model picker). Skills and subagents
inherit the session model by default, but sensitive skills can request a
specific model explicitly by passing `model: <slug>` to the `Task` tool.

Classify each skill by workload and choose models that match:

| Tier | Workload | Recommended Cursor models | Example skills |
|------|----------|---------------------------|----------------|
| **Light** | Read-only status checks, formatting, simple lookups | Fast Sonnet tier / cheaper completion models | `/help`, `/sprint-status`, `/story-readiness`, `/scope-check`, `/project-stage-detect`, `/changelog`, `/patch-notes`, `/onboard` |
| **Standard** | Implementation, per-system design authoring, analysis | Latest thinking Sonnet (project default) | Everything not in the other two tiers |
| **Heavy** | Multi-document synthesis, phase gate verdicts, cross-system review | Latest thinking Opus / GPT Codex | `/review-all-gdds`, `/architecture-review`, `/gate-check` |

Never hard-code a model slug in a skill — Cursor's model roster changes. Use
workload language ("latest thinking Opus", "cheaper completion model") and let
the user override per-run when needed.

## Subagents vs Agent Teams

This project uses two distinct multi-agent patterns:

### Subagents (current, always active)
Spawned via `Task` within a single Cursor session. Used by all `team-*` skills
and orchestration skills. Subagents share the session's permission context, run
sequentially or in parallel within the session, and return results to the parent.

**When to spawn in parallel**: If two subagents' inputs are independent (neither
needs the other's output to begin), spawn both Task calls simultaneously rather
than waiting. Example: `/review-all-gdds` Phase 1 (consistency) and Phase 2
(design theory) are independent — spawn both at the same time.

### Agent Teams (experimental — opt-in)
Multiple independent Cursor *sessions* running simultaneously, coordinated
via a shared task list. Each session has its own context window and token
budget. In Cursor, this maps to running several chat tabs (or `cursor-agent`
CLI instances) on the same repo, ideally using separate git worktrees so they
don't collide on writes.

**Use agent teams when**:
- Work spans multiple subsystems that will not touch the same files
- Each workstream would take >30 minutes and benefits from true parallelism
- A senior agent (technical-director, producer) needs to coordinate 3+ specialist
  sessions working on different epics simultaneously

**Do not use agent teams when**:
- One session's output is required as input for another (use sequential subagents)
- The task fits in a single session's context (use subagents instead)
- Cost is a concern — each team member burns tokens independently

**Current status**: Not yet used in this project. Document usage here when first adopted.

## Parallel Task Protocol

When an orchestration skill spawns multiple independent agents:

1. Issue all independent Task calls before waiting for any result
2. Collect all results before proceeding to dependent phases
3. If any agent is BLOCKED, surface it immediately — do not silently skip
4. Always produce a partial report if some agents complete and others block
