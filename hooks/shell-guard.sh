#!/bin/bash
# Cursor beforeShellExecution hook: dangerous-command guard
#
# Replicates the deny list that used to live in .claude/settings.json for the
# Claude Code version of this template. Blocks destructive or secret-leaking
# commands and asks the user for confirmation on anything ambiguous.
#
# Input schema (beforeShellExecution):
#   { "command": "<the shell command about to run>", ... }
# Output schema:
#   { "permission": "allow" | "deny" | "ask", "user_message": "...",
#     "agent_message": "..." }
#
# Exit code 0 = success; non-zero = fail open unless hooks.json sets failClosed.

INPUT=$(cat)

# Parse command (jq preferred, grep fallback)
if command -v jq >/dev/null 2>&1; then
    COMMAND=$(echo "$INPUT" | jq -r '.command // empty')
else
    COMMAND=$(echo "$INPUT" | grep -oE '"command"[[:space:]]*:[[:space:]]*"[^"]*"' | sed 's/"command"[[:space:]]*:[[:space:]]*"//;s/"$//')
fi

if [ -z "$COMMAND" ]; then
    echo '{"permission":"allow"}'
    exit 0
fi

deny() {
    local reason="$1"
    printf '{"permission":"deny","user_message":"Blocked by shell-guard: %s","agent_message":"Blocked by shell-guard: %s"}\n' "$reason" "$reason"
    exit 0
}

# --- Hard denies (no confirmation, never allowed) --------------------------

# rm -rf on any path (including rm -rf /, ~, *, etc.)
if echo "$COMMAND" | grep -qE '\brm[[:space:]]+(-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r)'; then
    deny "rm -rf is destructive and disallowed"
fi

# git push --force / -f (use --force-with-lease if you must)
if echo "$COMMAND" | grep -qE '\bgit[[:space:]]+push([[:space:]]+[^[:space:]]+)*[[:space:]]+(--force|-f)([[:space:]]|$)'; then
    deny "force push is disallowed"
fi

# git reset --hard (loses work; require manual override)
if echo "$COMMAND" | grep -qE '\bgit[[:space:]]+reset[[:space:]]+--hard'; then
    deny "git reset --hard is disallowed (may discard uncommitted work)"
fi

# git clean -f / -fd (deletes untracked files)
if echo "$COMMAND" | grep -qE '\bgit[[:space:]]+clean[[:space:]]+(-[a-zA-Z]*f|.*--force)'; then
    deny "git clean -f is disallowed (may delete untracked files)"
fi

# sudo — elevate only through a controlled shell, never from an AI tool call
if echo "$COMMAND" | grep -qE '(^|[[:space:]]|;|&&|\|\|)sudo([[:space:]]|$)'; then
    deny "sudo is disallowed from agent shells"
fi

# chmod 777 (world-writable; security hole)
if echo "$COMMAND" | grep -qE '\bchmod[[:space:]]+([ugoa]*[+=]?rwx|777)([[:space:]]|$)'; then
    deny "chmod 777 / world-writable permissions are disallowed"
fi

# Reading or writing .env files (secret leakage)
if echo "$COMMAND" | grep -qE '(cat|type|less|more|head|tail|bat|nl)[[:space:]]+[^[:space:]]*\.env(\b|[^a-zA-Z])'; then
    deny "reading .env files is disallowed (possible secret leakage)"
fi
if echo "$COMMAND" | grep -qE '>[[:space:]]*[^[:space:]]*\.env(\b|[^a-zA-Z])'; then
    deny "writing to .env files via redirection is disallowed"
fi

# --- Default: allow ---------------------------------------------------------
echo '{"permission":"allow"}'
exit 0
