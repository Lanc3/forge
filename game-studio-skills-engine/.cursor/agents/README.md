# Agent Briefs (reference material)

**These files are NOT live agent definitions in Cursor.** Cursor ships with
all 49 of these roles as native subagents, spawned via the `Task` tool with
`subagent_type: "<name>"`.

These markdown files are **reference briefs** that skills load to inject
CCGS-specific context (domain boundaries, escalation paths, collaboration
protocol, responsibilities) into the subagent's prompt at spawn time. Without
the brief, Cursor's native subagent would know its role generically but not
the studio hierarchy and coordination rules that make CCGS work.

## How skills use these briefs

Every skill that needs a specialist does this:

1. Read the matching brief from `.cursor/agents/<name>.md`
2. Spawn the subagent with `Task(subagent_type: "<name>", prompt: "<brief> + <task>")`

The brief carries forward:

- Responsibilities and explicit non-responsibilities
- Escalation paths (who to ask when blocked)
- Domain boundaries (what files the agent can/can't touch)
- Collaboration protocol (Question → Options → Decision → Draft → Approval)
- Handoff expectations to other agents

## The 49 roles, mapped to native Cursor subagents

All filenames here match the `subagent_type` value you pass to `Task`.

### Directors (Tier 1)

`creative-director`, `technical-director`, `producer`

### Leads (Tier 2)

`game-designer`, `lead-programmer`, `art-director`, `audio-director`,
`narrative-director`, `qa-lead`, `release-manager`, `localization-lead`

### Specialists (Tier 3)

`gameplay-programmer`, `engine-programmer`, `ai-programmer`,
`network-programmer`, `tools-programmer`, `ui-programmer`,
`systems-designer`, `level-designer`, `economy-designer`,
`technical-artist`, `sound-designer`, `writer`, `world-builder`,
`ux-designer`, `prototyper`, `performance-analyst`, `devops-engineer`,
`analytics-engineer`, `security-engineer`, `qa-tester`,
`accessibility-specialist`, `live-ops-designer`, `community-manager`

### Engine specialists

- **Godot**: `godot-specialist`, `godot-gdscript-specialist`, `godot-csharp-specialist`, `godot-shader-specialist`, `godot-gdextension-specialist`
- **Unity**: `unity-specialist`, `unity-ui-specialist`, `unity-shader-specialist`, `unity-dots-specialist`, `unity-addressables-specialist`
- **Unreal**: `unreal-specialist`, `ue-gas-specialist`, `ue-replication-specialist`, `ue-umg-specialist`, `ue-blueprint-specialist`

## What the YAML frontmatter fields mean here

The original frontmatter (`name`, `description`, `tools`, `model`, `maxTurns`,
`skills`) is from the Claude Code version of CCGS. In Cursor it is **ignored
at runtime** — Cursor's native subagent controls its own toolset. Treat those
fields as documentation of intent.

`description` is still useful: skills can surface it when picking which
specialist to spawn.

## Ignoring briefs

If a skill spawns a subagent without loading the brief, nothing breaks — the
native Cursor subagent will still do the job, just without CCGS's custom
hierarchy and domain-boundary guidance. Prefer loading the brief for any work
that touches multiple systems or crosses department lines.
