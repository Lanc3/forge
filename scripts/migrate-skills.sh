#!/bin/bash
# migrate-skills.sh — one-shot copier that pulls your ~/.cursor/skills-cursor
# directory into this project's root-level `skills/` folder so everything
# lives in one place (and survives a wipe of `.forge/`, which is treated as
# a runtime cache).
#
# Existing project skills with the same name are left alone (so your
# workspace copy wins over the home-folder copy).
#
# Usage (from the project root, Git Bash / WSL / macOS / Linux):
#   bash scripts/migrate-skills.sh

set -euo pipefail

SRC="${HOME}/.cursor/skills-cursor"
DST="skills"

if [ ! -d "$SRC" ]; then
    echo "No skills found at $SRC — nothing to migrate."
    exit 0
fi

mkdir -p "$DST"

migrated=0
skipped=0
for dir in "$SRC"/*/; do
    [ -d "$dir" ] || continue
    name=$(basename "$dir")
    target="$DST/$name"
    if [ -e "$target" ]; then
        echo "SKIP  $name (already in $DST)"
        skipped=$((skipped + 1))
        continue
    fi
    cp -r "$dir" "$target"
    echo "COPY  $name"
    migrated=$((migrated + 1))
done

echo ""
echo "Done: $migrated migrated, $skipped already present."
echo "Discovery will keep working either way — the root-level skills/ folder"
echo "is the first root searched, followed by .forge/skills, .cursor/skills,"
echo "and finally ~/.cursor/skills-cursor."
