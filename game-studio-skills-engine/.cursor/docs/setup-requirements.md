# Setup Requirements

This template requires a few tools to be installed for full functionality.
All hooks fail gracefully if tools are missing — nothing will break, but
you'll lose validation features.

## Required

| Tool | Purpose | Install |
| ---- | ---- | ---- |
| **Git** | Version control, branch management | [git-scm.com](https://git-scm.com/) |
| **Cursor** | AI-first IDE (ships the subagents, skills, and hooks used by this template) | [cursor.com/download](https://cursor.com/download) |

## Recommended

| Tool | Used By | Purpose | Install |
| ---- | ---- | ---- | ---- |
| **jq** | Hooks (4 of 8) | JSON parsing in commit/push/asset/agent hooks | See below |
| **Python 3** | Hooks (2 of 8) | JSON validation for data files | [python.org](https://www.python.org/) |
| **Bash** | All hooks | Shell script execution | Included with Git for Windows |

### Installing jq

**Windows** (any of these):
```
winget install jqlang.jq
choco install jq
scoop install jq
```

**macOS**:
```
brew install jq
```

**Linux**:
```
sudo apt install jq     # Debian/Ubuntu
sudo dnf install jq     # Fedora
sudo pacman -S jq       # Arch
```

## Platform Notes

### Windows
- Git for Windows includes **Git Bash**, which provides the `bash` command
  used by all hooks in `settings.json`
- Ensure Git Bash is on your PATH (default if installed via the Git installer)
- Hooks use `bash .cursor/hooks/[name].sh` — this works on Windows because
  Cursor invokes commands through a shell that can find `bash.exe`

### macOS / Linux
- Bash is available natively
- Install `jq` via your package manager for full hook support

## Verifying Your Setup

Run these commands to check prerequisites:

```bash
git --version          # Should show git version
bash --version         # Should show bash version
jq --version           # Should show jq version (optional)
python3 --version      # Should show python version (optional)
```

## What Happens Without Optional Tools

| Missing Tool | Effect |
| ---- | ---- |
| **jq** | Commit validation, push protection, asset validation, and agent audit hooks silently skip their checks. Commits and pushes still work. |
| **Python 3** | JSON data file validation in commit and asset hooks is skipped. Invalid JSON can be committed without warning. |
| **Both** | All hooks still execute without error (exit 0) but provide no validation. You're flying without safety nets. |

## Using the Template

Open the project folder in Cursor (IDE or CLI). The agent session will:
- Auto-load the always-apply studio rule at `.cursor/rules/studio-protocol.mdc`
- Wire hooks defined in `.cursor/hooks.json` (session start, shell guard, etc.)
- Apply path-scoped rules from `.cursor/rules/*.mdc` when you open matching files
- Discover all 72 skills in `.cursor/skills/` — invoke with `/` in chat
- Spawn the 49 CCGS specialists via the `Task` tool using their `subagent_type`

If running in Cursor CLI, optionally wire the status line by adding this to
`~/.cursor/cli-config.json`:

```json
{
  "statusLine": {
    "type": "command",
    "command": "bash .cursor/statusline.sh",
    "padding": 2
  }
}
```
