# Cursor Code Game Studios — Studio Agent Architecture

Indie game development managed through 49 specialist subagents inside a single
Cursor session. Each subagent owns a specific domain, enforcing separation of
concerns and quality gates.

## Technology Stack

- **Engine**: [CHOOSE: Godot 4 / Unity / Unreal Engine 5]
- **Language**: [CHOOSE: GDScript / C# / C++ / Blueprint]
- **Version Control**: Git with trunk-based development
- **Build System**: [SPECIFY after choosing engine]
- **Asset Pipeline**: [SPECIFY after choosing engine]

> Engine-specialist subagents exist for Godot 4, Unity, and Unreal Engine 5
> with dedicated sub-specialists (e.g. `godot-gdscript-specialist`,
> `unity-dots-specialist`, `ue-gas-specialist`). Use the set matching your
> engine — they are spawned via Cursor's `Task` tool by `subagent_type`.

## Project Structure

See `.cursor/docs/directory-structure.md`.

## Engine Version Reference

See `docs/engine-reference/godot/VERSION.md` (or the folder matching your
engine — only the chosen one needs to be pinned).

## Technical Preferences

See `.cursor/docs/technical-preferences.md`.

## Coordination Rules

See `.cursor/docs/coordination-rules.md`. Key points:

1. **Vertical delegation** — directors → leads → specialists
2. **Horizontal consultation only** at the same tier
3. **Escalation** — design → `creative-director`; technical → `technical-director`; cross-department → `producer`
4. **Change propagation** is coordinated by `producer`
5. **Domain boundaries** — subagents must not modify files outside their domain without explicit delegation

## Collaboration Protocol

**User-driven collaboration, not autonomous execution.**
Every task follows: **Question → Options → Decision → Draft → Approval**

- Agents MUST ask "May I write this to [filepath]?" before using Write/Edit tools
- Agents MUST show drafts or summaries before requesting approval
- Multi-file changes require explicit approval for the full changeset
- No commits without user instruction

See `docs/COLLABORATIVE-DESIGN-PRINCIPLE.md` for the full protocol and examples.

## Subagent Invocation

All 49 studio roles map 1:1 to Cursor's native `subagent_type` values in the
`Task` tool. Before spawning a subagent, read its CCGS brief at
`.cursor/agents/<name>.md` and include the relevant guidance (domain
boundaries, escalation paths, responsibilities) in the subagent's prompt.

Example:

```
Task(
  subagent_type: "gameplay-programmer",
  description: "Implement damage formula",
  prompt: "<contents of .cursor/agents/gameplay-programmer.md as brief> + <story ticket>"
)
```

> **First session?** If the project has no engine configured and no game
> concept, run `/start` for guided onboarding.

## Coding Standards

See `.cursor/docs/coding-standards.md`. Path-scoped rules auto-apply via
`.cursor/rules/*.mdc` when editing files under `src/gameplay/`, `src/core/`,
`src/ai/`, `src/networking/`, `src/ui/`, `design/gdd/`, `tests/`, etc.

## Context Management

See `.cursor/docs/context-management.md`.
