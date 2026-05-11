from __future__ import annotations

import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Generator

from clo.core.git_ops import GitError, run_git


def create_worktree(repo_path: Path, branch: str, worktree_name: str) -> Path:
    worktree_dir = repo_path / ".clo-worktrees" / worktree_name
    worktree_dir.parent.mkdir(parents=True, exist_ok=True)
    run_git("worktree", "add", "--detach", str(worktree_dir), branch, cwd=repo_path)
    return worktree_dir


def remove_worktree(repo_path: Path, worktree_path: Path) -> None:
    try:
        run_git("worktree", "remove", str(worktree_path), "--force", cwd=repo_path)
    except GitError:
        if worktree_path.exists():
            shutil.rmtree(worktree_path)
        try:
            run_git("worktree", "prune", cwd=repo_path)
        except GitError:
            pass


def cleanup_orphaned_worktrees(repo_path: Path, active_run_id: str | None = None) -> list[Path]:
    worktrees_dir = repo_path / ".clo-worktrees"
    if not worktrees_dir.exists():
        return []

    cleaned: list[Path] = []
    for entry in worktrees_dir.iterdir():
        if not entry.is_dir():
            continue
        if active_run_id and active_run_id in entry.name:
            continue
        remove_worktree(repo_path, entry)
        cleaned.append(entry)

    return cleaned


@contextmanager
def worktree_context(
    repo_path: Path, branch: str, name: str
) -> Generator[Path, None, None]:
    worktree_path = create_worktree(repo_path, branch, name)
    try:
        yield worktree_path
    finally:
        remove_worktree(repo_path, worktree_path)
