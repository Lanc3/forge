<p align="center">
  <h1 align="center">Cursor Code Game Studios</h1>
  <p align="center">
    Turn a single Cursor session into a full game development studio.
    <br />
    49 specialist subagents. 72 skills. One coordinated AI team.
  </p>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License"></a>
  <a href=".cursor/agents"><img src="https://img.shields.io/badge/subagents-49-blueviolet" alt="49 Subagents"></a>
  <a href=".cursor/skills"><img src="https://img.shields.io/badge/skills-72-green" alt="72 Skills"></a>
  <a href=".cursor/hooks"><img src="https://img.shields.io/badge/hooks-12-orange" alt="12 Hooks"></a>
  <a href=".cursor/rules"><img src="https://img.shields.io/badge/rules-12-red" alt="12 Rules"></a>
  <a href="https://cursor.com"><img src="https://img.shields.io/badge/built%20for-Cursor-black" alt="Built for Cursor"></a>
</p>

---

## Why This Exists

Building a game solo with AI is powerful — but a single chat session has no structure. No one stops you from hardcoding magic numbers, skipping design docs, or writing spaghetti code. There's no QA pass, no design review, no one asking "does this actually fit the game's vision?"

**Cursor Code Game Studios** solves this by giving your Cursor session the structure of a real studio. Instead of one general-purpose assistant, you get 49 specialized subagents organized into a studio hierarchy — directors who guard the vision, department leads who own their domains, and specialists who do the hands-on work. Each role has defined responsibilities, escalation paths, and quality gates, enforced by a collaborative protocol (Question → Options → Decision → Draft → Approval).

The result: you still make every decision, but now you have a team that asks the right questions, catches mistakes early, and keeps your project organized from first brainstorm to launch.

> This template is the Cursor port of [Claude Code Game Studios](https://github.com/Donchitos/Claude-Code-Game-Studios). Same studio concept, ported to Cursor's native subagents, skills, rules, and hooks.

---

## Table of Contents

- [What's Included](#whats-included)
- [How It Works on Cursor](#how-it-works-on-cursor)
- [Studio Hierarchy](#studio-hierarchy)
- [Slash Commands](#slash-commands)
- [Getting Started](#getting-started)
- [Project Structure](#project-structure)
- [Design Philosophy](#design-philosophy)
- [Customization](#customization)
- [Platform Support](#platform-support)
- [License](#license)

---

## What's Included

| Category | Count | Description |
|----------|-------|-------------|
| **Subagent briefs** | 49 | Reference briefs at `.cursor/agents/` that skills load before spawning Cursor's native subagents via `Task(subagent_type=…)` |
| **Skills** | 72 | Slash commands for every workflow phase (`/start`, `/design-system`, `/create-epics`, `/create-stories`, `/dev-story`, `/story-done`, etc.) |
| **Hooks** | 12 | Automated validation on shell commands, file edits, session lifecycle, context compaction, and subagent audit trail |
| **Rules** | 12 | Path-scoped coding standards in `.cursor/rules/*.mdc` that auto-apply when editing gameplay, engine, AI, UI, network code, plus the always-on `studio-protocol` rule |
| **Templates** | 39 | Document templates for GDDs, UX specs, ADRs, sprint plans, HUD design, accessibility, and more |

## How It Works on Cursor

The three pieces Cursor natively supports map 1:1 to CCGS's three pieces:

| CCGS piece | Cursor surface | Trigger |
|---|---|---|
| **Skill** (`.cursor/skills/<name>/SKILL.md`) | Agent Skill | Invoke with `/<name>` in chat, or the agent applies it automatically when its description matches |
| **Rule** (`.cursor/rules/<name>.mdc`) | Project rule | Auto-applied when `globs` match the open file, or always when `alwaysApply: true` |
| **Hook** (`.cursor/hooks.json`) | Project hook | Fires on matching event (`sessionStart`, `beforeShellExecution`, `afterFileEdit`, `preCompact`, `stop`, `subagentStart/Stop`) |
| **Agent brief** (`.cursor/agents/<name>.md`) | Reference doc for the 49 native Cursor `subagent_type`s | Skill loads the brief and passes it to `Task(subagent_type="…", prompt="<brief>+<task>")` |

All 49 CCGS roles — `creative-director`, `game-designer`, `gameplay-programmer`, `godot-specialist`, `unity-dots-specialist`, `ue-gas-specialist`, `qa-lead`, `live-ops-designer`, and so on — exist natively in Cursor's `Task` tool. The briefs in `.cursor/agents/` layer CCGS-specific escalation rules and domain boundaries on top of those native agents.

## Studio Hierarchy

Three tiers, matching how real studios operate:

```
Tier 1 — Directors
  creative-director    technical-director    producer

Tier 2 — Department Leads
  game-designer        lead-programmer       art-director
  audio-director       narrative-director    qa-lead
  release-manager      localization-lead

Tier 3 — Specialists
  gameplay-programmer  engine-programmer     ai-programmer
  network-programmer   tools-programmer      ui-programmer
  systems-designer     level-designer        economy-designer
  technical-artist     sound-designer        writer
  world-builder        ux-designer           prototyper
  performance-analyst  devops-engineer       analytics-engineer
  security-engineer    qa-tester             accessibility-specialist
  live-ops-designer    community-manager

Engine Specialists
  Godot   : godot-specialist + gdscript / csharp / shader / gdextension
  Unity   : unity-specialist + ui / shader / dots / addressables
  Unreal  : unreal-specialist + gas / replication / umg / blueprint
```

## Slash Commands

Skills are organized by phase of development. A non-exhaustive tour:

| Phase | Commands |
|---|---|
| **Concept** | `/start`, `/brainstorm`, `/map-systems` |
| **Technical Setup** | `/setup-engine`, `/test-setup`, `/test-helpers` |
| **Systems Design** | `/design-system`, `/design-review`, `/review-all-gdds`, `/consistency-check`, `/art-bible`, `/ux-design`, `/ux-review` |
| **Pre-Production** | `/create-architecture`, `/architecture-decision`, `/architecture-review`, `/create-control-manifest`, `/create-epics`, `/create-stories` |
| **Production** | `/sprint-plan`, `/story-readiness`, `/dev-story`, `/code-review`, `/story-done`, `/qa-plan`, `/smoke-check`, `/bug-report`, `/bug-triage` |
| **Polish** | `/perf-profile`, `/balance-check`, `/playtest-report`, `/regression-suite`, `/security-audit`, `/soak-test`, `/tech-debt`, `/test-evidence-review`, `/test-flakiness` |
| **Release** | `/release-checklist`, `/launch-checklist`, `/changelog`, `/patch-notes`, `/milestone-review`, `/team-release` |
| **Live ops** | `/team-live-ops`, `/hotfix`, `/day-one-patch` |
| **Meta** | `/help`, `/onboard`, `/project-stage-detect`, `/gate-check`, `/sprint-status`, `/scope-check`, `/adopt`, `/propagate-design-change`, `/reverse-document`, `/prototype`, `/quick-design` |
| **Team orchestration** | `/team-combat`, `/team-narrative`, `/team-level`, `/team-ui`, `/team-audio`, `/team-polish`, `/team-qa`, `/team-release`, `/team-live-ops` |

See `.cursor/docs/skills-reference.md` for the full list of 72 and `.cursor/docs/workflow-catalog.yaml` for the phase-gate definition.

## Getting Started

1. **Install Cursor** — [cursor.com/download](https://cursor.com/download)
2. **Copy this template** to a new project folder, or use it directly. No build step required.
3. **Open the folder in Cursor.** The always-apply rule at `.cursor/rules/studio-protocol.mdc` loads into every session; path-scoped rules apply when you open matching files.
4. (Optional, recommended) **Install `jq`, `python3`, and `bash`** for full hook support — see `.cursor/docs/setup-requirements.md`. Hooks fail gracefully if tools are missing.
5. **Start a chat** and type `/start`. The onboarding skill asks where you are (no idea, vague idea, clear concept, existing work) and routes you to the right workflow. No assumptions.

For resuming work on an existing game project: type `/adopt` or `/project-stage-detect` — both skills analyze what exists and recommend next steps.

## Project Structure

```
.cursor/               # Cursor-surface CCGS config
  agents/              # 49 reference briefs (loaded by skills before Task calls)
  docs/                # Workflow catalog, coordination rules, templates, engine refs
  hooks/               # 12 shell scripts for hook events
  hooks.json           # Hook wiring (sessionStart, beforeShellExecution, etc.)
  rules/               # 12 .mdc rules (11 path-scoped + 1 always-apply)
  skills/              # 72 skills (each with SKILL.md)
  statusline.sh        # CLI status line (optional)

design/                # Game design output (GDDs, UX specs, narrative, art bible)
docs/                  # Architecture output (ADRs, engine reference, workflow guide)
prototypes/            # Throwaway code validating concepts
production/            # Sprints, milestones, bugs, session logs
src/                   # Game source code (engine-routed)
tests/                 # Automated test suite
assets/                # Binary assets (shaders, data files, art, audio)

AGENTS.md              # Project-root master config (Cursor equivalent of CLAUDE.md)
README.md              # This file
```

## Design Philosophy

**Collaborative, not autonomous.** Every task follows: *Question → Options → Decision → Draft → Approval.* Agents ask clarifying questions, present 2–4 options with trade-offs, wait for your choice, then draft, then get approval before writing files. You make every decision; the agents bring the structure.

**Verification-Driven Development.** Every system has a GDD with testable acceptance criteria. Every story embeds its GDD requirement, ADR guidance, and expected test evidence. `/story-done` verifies each AC before marking work complete. `/gate-check` verifies phase readiness before advancement.

**Engine-version-aware.** The `docs/engine-reference/` folder pins API snapshots for your chosen engine version. Specialists are instructed to look up APIs here before writing code — the underlying model's training data is almost always behind the engine's current release.

**Domain boundaries enforced.** A gameplay-programmer writes under `src/gameplay/`, not under `src/networking/`. Cross-domain work is coordinated by the `producer`. Change propagation across GDDs/ADRs is tracked by `/propagate-design-change`.

## Customization

- **Rules** — add your own `.cursor/rules/<name>.mdc` with `description`, `globs`, and `alwaysApply`. See `.cursor/docs/rules-reference.md`.
- **Hooks** — add entries to `.cursor/hooks.json`. See `.cursor/docs/hooks-reference.md` for event names and input schemas.
- **Skills** — drop a new skill folder under `.cursor/skills/<name>/SKILL.md`. Pattern: `name`, `description` (third-person, WHAT+WHEN), body with clear phases. See `.cursor/docs/skills-reference.md`.
- **Agent briefs** — edit `.cursor/agents/<name>.md` to tighten or loosen a specialist's responsibilities. Skills load these briefs automatically.
- **Templates** — `.cursor/docs/templates/` holds 39 document templates. Copy and adapt.

## Platform Support

- **Windows** — tested. Hooks use Git Bash via `bash .cursor/hooks/<name>.sh` — install [Git for Windows](https://git-scm.com/download/win) which includes Git Bash.
- **macOS / Linux** — bash is native; install `jq` via your package manager for full hook support.

## License

MIT. See `LICENSE`.

---

Built on the foundation of [Claude Code Game Studios](https://github.com/Donchitos/Claude-Code-Game-Studios). Same studio concept, ported to Cursor's native surfaces.
