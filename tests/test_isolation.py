from __future__ import annotations

from pathlib import Path

import pytest

from clo.core.git_ops import (
    create_worktree,
    registered_worktrees,
    remove_worktree,
    worktree_context,
)
from tests.git_helpers import checkout_branch, create_branch, current_branch


class TestWorktreeLifecycle:
    def test_create_and_remove(self, git_repo: Path) -> None:
        initial = current_branch(cwd=git_repo)
        create_branch("test-branch", cwd=git_repo)
        checkout_branch(initial, cwd=git_repo)

        wt = create_worktree(git_repo, "test-branch", "wt-test")
        assert wt.exists()
        assert (wt / "README.md").exists()

        remove_worktree(git_repo, wt)
        assert not wt.exists()

    def test_context_manager_cleans_up(self, git_repo: Path) -> None:
        initial = current_branch(cwd=git_repo)
        create_branch("ctx-branch", cwd=git_repo)
        checkout_branch(initial, cwd=git_repo)

        with worktree_context(git_repo, "ctx-branch", "wt-ctx") as wt:
            assert wt.exists()
            assert (wt / "README.md").exists()

        assert not wt.exists()

    def test_context_manager_cleans_up_on_exception(self, git_repo: Path) -> None:
        initial = current_branch(cwd=git_repo)
        create_branch("exc-branch", cwd=git_repo)
        checkout_branch(initial, cwd=git_repo)

        with pytest.raises(RuntimeError):
            with worktree_context(git_repo, "exc-branch", "wt-exc") as wt:
                assert wt.exists()
                raise RuntimeError("simulated failure")

        assert not wt.exists()


class TestRegisteredWorktrees:
    def test_lists_only_worktrees_git_registered(self, git_repo: Path) -> None:
        initial = current_branch(cwd=git_repo)
        create_branch("stale-branch", cwd=git_repo)
        checkout_branch(initial, cwd=git_repo)

        wt = create_worktree(git_repo, "stale-branch", "wt-run-old-exp-001")
        (git_repo / ".clo-worktrees" / "look-alike").mkdir()

        assert registered_worktrees(git_repo) == [wt]

    def test_empty_directory(self, git_repo: Path) -> None:
        assert registered_worktrees(git_repo) == []
