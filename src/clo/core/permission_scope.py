"""Permission rules that confine a conversation's writes to the surface.

Reads, searches and listings are unscoped: the allow list carries the bare tool names, which
``dontAsk`` mode needs because it denies what is not allowed. The deny list carries only ``Edit``
rules, for a symlink whose target leaves the surface.

Pure derivation plus one filesystem scan. Nothing here imports the Claude Agent SDK; the
conversation driver passes the resulting rule strings to the CLI.

Rule strings use the CLI's absolute form: ``Tool(//absolute/path/**)``. The caller passes
the worktree's real path (``Path.resolve()``) and the effective surface.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from clo.models.manifest import SurfaceEntry


@dataclass(frozen=True)
class Link:
    """A symlink in the worktree: where it sits and the real path it resolves to."""

    path: Path
    target: Path


@dataclass(frozen=True)
class ScopeRules:
    allow: list[str]
    deny: list[str]


def _rule(tool: str, path: PurePosixPath | Path | str, *, below: bool = False) -> str:
    text = "/" + str(path) + ("/**" if below else "")
    return f"{tool}({text})"


def _is_within(path: PurePosixPath, root: PurePosixPath) -> bool:
    return path == root or root in path.parents


def _in_surface(
    target: PurePosixPath, worktree: PurePosixPath, surface: Sequence[SurfaceEntry]
) -> bool:
    for entry in surface:
        entry_path = worktree / entry.path.rstrip("/")
        if entry.directory:
            if _is_within(target, entry_path):
                return True
        elif target == entry_path:
            return True
    return False


def scope_rules(
    worktree: Path, surface: Sequence[SurfaceEntry], links: Sequence[Link]
) -> ScopeRules:
    root = PurePosixPath(worktree.as_posix())

    allow = ["Read", "Glob", "Grep"]
    for entry in surface:
        entry_path = root / entry.path.rstrip("/")
        allow.append(_rule("Edit", entry_path, below=entry.directory))

    deny: list[str] = []
    for link in links:
        link_path = PurePosixPath(link.path.as_posix())
        target = PurePosixPath(link.target.as_posix())
        if not _in_surface(target, root, surface):
            deny.append(_rule("Edit", link_path))
            deny.append(_rule("Edit", link_path, below=True))
    return ScopeRules(allow=allow, deny=deny)


def find_links(worktree: Path) -> list[Link]:
    """List the symlinks under the worktree with their resolved targets.

    Does not descend into or list ``.git``. Symlinked directories are listed, not followed.
    """
    root = worktree.resolve()
    found: list[Link] = []
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(current)
        if base == root and ".git" in dirnames:
            dirnames.remove(".git")
        for name in sorted(dirnames + filenames):
            if base == root and name == ".git":
                continue
            candidate = base / name
            if candidate.is_symlink():
                found.append(Link(path=candidate, target=Path(os.path.realpath(candidate))))
        dirnames[:] = [d for d in dirnames if not (base / d).is_symlink()]
    return found
