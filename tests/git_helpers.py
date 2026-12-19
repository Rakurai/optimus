"""Git fixture helpers: build repositories, branches and commits for tests."""

from __future__ import annotations

from pathlib import Path

import git

from clo.core.git_ops import GitError, _repo


def init_repo(path: Path) -> None:
    repo = git.Repo.init(path)
    with repo.config_writer() as cw:
        cw.set_value("user", "email", "clo@local")
        cw.set_value("user", "name", "CLO")


def add_and_commit(message: str, *, cwd: Path, paths: list[str] | None = None) -> str:
    repo = _repo(cwd)
    if paths:
        repo.git.add(*paths)
    else:
        repo.git.add("-A")
    repo.git.commit(allow_empty=True, m=message)
    return repo.head.commit.hexsha


def create_branch(branch: str, *, cwd: Path) -> None:
    _repo(cwd).create_head(branch).checkout()


def create_branch_ref(branch: str, *, at: str, cwd: Path) -> None:
    """Create ``branch`` at commit ``at`` without checking it out; fails if it exists."""
    _repo(cwd).git.update_ref(f"refs/heads/{branch}", at, "0" * 40)


def checkout_branch(branch: str, *, cwd: Path) -> None:
    repo = _repo(cwd)
    if branch not in repo.heads:
        raise GitError(f"Branch not found: {branch}")
    repo.heads[branch].checkout()


def current_branch(*, cwd: Path) -> str:
    return _repo(cwd).active_branch.name


def commit_tree_to_branch(*, tree: str, message: str, branch: str, parent: str, cwd: Path) -> str:
    """Commit ``tree`` on ``branch`` as a child of ``parent``, moving the ref compare-and-swap."""
    repo = _repo(cwd)
    sha = str(repo.git.commit_tree(tree, "-p", parent, "-m", message)).strip()
    repo.git.update_ref(f"refs/heads/{branch}", sha, parent)
    return sha


def get_head_sha(*, cwd: Path) -> str:
    return _repo(cwd).head.commit.hexsha
