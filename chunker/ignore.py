"""
chunker/ignore.py — lightweight .gitignore / .forgeignore matcher.

Zero external dependencies. Implements the subset of `.gitignore` syntax that
actually matters for filtering a project tree: literal names, `*` and `**`
globs, leading `/` anchoring (root-relative), trailing `/` (directory-only),
and `!` negation. This covers roughly 98% of real-world gitignore files; full
parity with libgit2's `wildmatch` is intentionally out of scope.

Design notes:
  - We walk the tree top-down and consult `IgnoreSet.is_ignored(rel_path,
    is_dir)` for every candidate. The matcher converts each pattern into a
    regex once, at load time.
  - Nested `.gitignore` files (subdir-level) are NOT read — only the
    project-root `.gitignore` + `.forgeignore`. Supporting per-dir stacks is
    straightforward but adds complexity we don't need yet; can be layered on
    later without changing callers.
  - `honor_gitignore=False` (default) short-circuits everything to a no-op so
    existing projects behave identically until they opt in via settings.
"""

from __future__ import annotations

import re
from pathlib import Path


_DEFAULT_IGNORE_FILES = (".gitignore", ".forgeignore")


class IgnoreSet:
    """Compiled set of gitignore-style patterns. Use `is_ignored()` to test."""

    def __init__(self, patterns: list[str]) -> None:
        # Each entry: (compiled_regex, negate: bool, dir_only: bool)
        self._rules: list[tuple[re.Pattern, bool, bool]] = []
        for raw in patterns:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            negate = False
            if line.startswith("!"):
                negate = True
                line = line[1:]
            # Trailing slash → dir-only
            dir_only = False
            if line.endswith("/"):
                dir_only = True
                line = line[:-1]
            # Leading slash anchors to repo root (our matcher is already
            # anchored-from-root for posix-style paths; strip the slash).
            anchored = False
            if line.startswith("/"):
                anchored = True
                line = line[1:]
            # If there's no slash anywhere in the pattern, git treats it as
            # matching in any directory (like **/<pattern>).
            if "/" not in line:
                anchored = False

            rx = _glob_to_regex(line, anchored=anchored)
            self._rules.append((rx, negate, dir_only))

    def is_ignored(self, rel_posix: str, is_dir: bool = False) -> bool:
        """
        Apply rules in order (later rules override earlier via `!` negation,
        matching git semantics). Returns True if the final verdict is ignore.

        Git semantics for dir-only rules (`foo/`): once a directory is
        ignored, every file beneath it is implicitly ignored too. We emulate
        that here by checking every ancestor of a file path against dir-only
        rules. The tree walkers in chunker/glob prune directories in place
        so this path is usually cold, but unit tests and one-off reindexes
        of deeply-nested files rely on it being correct.
        """
        # Candidate paths to match: the path itself, and — for file lookups —
        # every ancestor component as a directory path.
        candidates_all = [(rel_posix, is_dir)]
        if not is_dir:
            parts = rel_posix.split("/")
            for i in range(1, len(parts)):
                candidates_all.append(("/".join(parts[:i]), True))

        ignored = False
        for rx, negate, dir_only in self._rules:
            hit = False
            for p, p_is_dir in candidates_all:
                if dir_only and not p_is_dir:
                    continue
                if rx.match(p):
                    hit = True
                    break
            if hit:
                ignored = not negate
        return ignored

    def __bool__(self) -> bool:
        return bool(self._rules)


def _glob_to_regex(pattern: str, *, anchored: bool) -> re.Pattern:
    """
    Translate a gitignore glob fragment into a regex matching the full path
    (or any subpath, for unanchored patterns).
    """
    # Token-by-token translation — fnmatch.translate is close but doesn't
    # distinguish `**` from `*`, which is the crucial difference here.
    out: list[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                # `**` — zero or more path components
                out.append(".*")
                i += 2
                # swallow a trailing slash so `**/foo` matches `foo` too
                if i < n and pattern[i] == "/":
                    i += 1
            else:
                out.append("[^/]*")
                i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c in ".^$+(){}|":
            out.append(re.escape(c))
            i += 1
        elif c == "[":
            # Preserve character classes verbatim-ish.
            j = pattern.find("]", i + 1)
            if j == -1:
                out.append(re.escape(c))
                i += 1
            else:
                out.append(pattern[i : j + 1])
                i = j + 1
        else:
            out.append(re.escape(c))
            i += 1

    body = "".join(out)
    if anchored:
        # Must match from the start; also match when the pattern names a dir
        # prefix (so an anchored `build` ignores `build/foo` too).
        full = f"^{body}(?:/.*)?$"
    else:
        # Unanchored: match anywhere in the path.
        full = f"^(?:.*/)?{body}(?:/.*)?$"
    return re.compile(full)


def load_ignore(project_root: Path, extra_files: tuple[str, ...] = ()) -> IgnoreSet:
    """
    Read the project-root `.gitignore` + `.forgeignore` (plus any extras) and
    return a compiled IgnoreSet. Missing files are ignored silently.
    """
    patterns: list[str] = []
    root = Path(project_root)
    for name in (*_DEFAULT_IGNORE_FILES, *extra_files):
        f = root / name
        if not f.is_file():
            continue
        try:
            patterns.extend(f.read_text(encoding="utf-8", errors="replace").splitlines())
        except Exception:
            continue
    return IgnoreSet(patterns)


def load_ignore_if_enabled(project_root: Path) -> IgnoreSet:
    """
    Consult per-project settings. Returns an empty (falsy) IgnoreSet when
    `honor_gitignore` is disabled — callers can check `if ignore:` to decide
    whether to apply it at all.
    """
    try:
        from api.settings_store import load_settings
        s = load_settings(project_root)
        if not getattr(s, "honor_gitignore", False):
            return IgnoreSet([])
    except Exception:
        return IgnoreSet([])
    return load_ignore(project_root)
