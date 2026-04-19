# Upgrading Cursor Code Game Studios

This template is a Cursor-native port of [Claude Code Game Studios](https://github.com/Donchitos/Claude-Code-Game-Studios) (CCGS). It is a fresh starting point for Cursor users, not a continuation of the CCGS version history. There is no v0.x upgrade path here — you start at the port's initial release.

If and when this template publishes new versions, use one of the strategies below to pull updates into your game project without losing your own content.

---

## What changes between template versions

Expect template updates to touch:

- **Skills** — `.cursor/skills/<name>/SKILL.md` get clarified, restructured, split, or merged
- **Agent briefs** — `.cursor/agents/<name>.md` get tightened responsibilities or updated escalation paths
- **Hooks** — `.cursor/hooks/*.sh` and `.cursor/hooks.json` may gain new checks or new event wiring
- **Rules** — `.cursor/rules/*.mdc` may gain frontmatter fields or tightened globs
- **Templates** — `.cursor/docs/templates/*.md` may add/remove required sections
- **Workflow catalog** — `.cursor/docs/workflow-catalog.yaml` may add phase artifacts or gates

Expect template updates to **not** touch your own game content under `design/`, `docs/` (except `docs/WORKFLOW-GUIDE.md` and `docs/engine-reference/`), `src/`, `tests/`, `assets/`, `production/`, `prototypes/`, or your configured `AGENTS.md`.

---

## Upgrade Strategies

### Strategy A — Git remote merge (recommended)

Best when: you cloned the template and have your own commits on top of it.

```bash
git remote add template <template-repo-url>
git fetch template main
git merge template/main --allow-unrelated-histories
```

Git flags conflicts only in files both you and the template changed. Files most likely to conflict:

- `AGENTS.md` — you filled in your engine and project choices; keep your content, accept structural changes
- `.cursor/docs/technical-preferences.md` — same
- `.cursor/rules/studio-protocol.mdc` — may gain new coordination clauses

### Strategy B — Cherry-pick a specific change

Best when: you only want a single new skill, hook, or rule.

```bash
git fetch template main
git log template/main --oneline      # find the commit you want
git cherry-pick <commit-hash>
```

### Strategy C — Manual diff

Best when: your repo has drifted significantly and a merge would be too noisy.

1. Clone the template fresh into a scratch folder
2. Diff the folders you care about (`.cursor/skills/`, `.cursor/rules/`, `.cursor/hooks*`)
3. Copy individual files across as needed

---

## Verifying the upgrade

After any upgrade method:

1. Reopen the project in Cursor (reloads rules + hooks.json)
2. Check the **Hooks** settings tab for parse errors
3. Run `/help` — confirms the skills index still resolves
4. Run `/project-stage-detect` — sanity check that your project state is still readable
5. For any renamed or removed skill, update references in your own docs

---

## Breaking changes policy

This template follows semver at the template level (not per-file):

- **Major** — skill or hook or rule schema changes that break existing projects without manual intervention
- **Minor** — new skills, hooks, rules, templates; non-breaking structural improvements
- **Patch** — bug fixes, wording clarifications, template-doc improvements

Breaking changes get a dedicated section in this file with migration steps.

---

## Where the history lives

The full pre-port upgrade history (v0.1 → v1.0 of Claude Code Game Studios) is in the [upstream CCGS repo's `UPGRADING.md`](https://github.com/Donchitos/Claude-Code-Game-Studios/blob/main/UPGRADING.md). Consult it if you're migrating from a Claude Code–based game project to this Cursor port; the structural changes between upstream versions are still informative.
