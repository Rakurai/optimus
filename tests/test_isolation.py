from __future__ import annotations

from pathlib import Path

import pytest

from clo.core.git_ops import create_branch, init_repo, run_git
from clo.core.isolation import (
    cleanup_orphaned_worktrees,
    create_worktree,
    remove_worktree,
    worktree_context,
)


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    init_repo(tmp_path)
    (tmp_path / "README.md").write_text("# Test\n")
    run_git("add", "-A", cwd=tmp_path)
    run_git("commit", "-m", "initial commit", cwd=tmp_path)
    return tmp_path


class TestWorktreeLifecycle:
    def test_create_and_remove(self, git_repo: Path) -> None:
        create_branch("test-branch", cwd=git_repo)
        run_git("checkout", "main", cwd=git_repo)

        wt = create_worktree(git_repo, "test-branch", "wt-test")
        assert wt.exists()
        assert (wt / "README.md").exists()

        remove_worktree(git_repo, wt)
        assert not wt.exists()

    def test_context_manager_cleans_up(self, git_repo: Path) -> None:
        create_branch("ctx-branch", cwd=git_repo)
        run_git("checkout", "main", cwd=git_repo)

        with worktree_context(git_repo, "ctx-branch", "wt-ctx") as wt:
            assert wt.exists()
            assert (wt / "README.md").exists()

        assert not wt.exists()

    def test_context_manager_cleans_up_on_exception(self, git_repo: Path) -> None:
        create_branch("exc-branch", cwd=git_repo)
        run_git("checkout", "main", cwd=git_repo)

        with pytest.raises(RuntimeError):
            with worktree_context(git_repo, "exc-branch", "wt-exc") as wt:
                assert wt.exists()
                raise RuntimeError("simulated failure")

        assert not wt.exists()


class TestCleanupOrphaned:
    def test_removes_stale_worktrees(self, git_repo: Path) -> None:
        create_branch("stale-branch", cwd=git_repo)
        run_git("checkout", "main", cwd=git_repo)

        wt = create_worktree(git_repo, "stale-branch", "stale-run-old")
        assert wt.exists()

        cleaned = cleanup_orphaned_worktrees(git_repo, active_run_id="run-current")
        assert len(cleaned) == 1
        assert not wt.exists()

    def test_preserves_active_worktrees(self, git_repo: Path) -> None:
        create_branch("active-branch", cwd=git_repo)
        run_git("checkout", "main", cwd=git_repo)

        wt = create_worktree(git_repo, "active-branch", "wt-run-current")
        assert wt.exists()

        cleaned = cleanup_orphaned_worktrees(git_repo, active_run_id="run-current")
        assert len(cleaned) == 0
        assert wt.exists()

        remove_worktree(git_repo, wt)

    def test_empty_directory(self, git_repo: Path) -> None:
        cleaned = cleanup_orphaned_worktrees(git_repo)
        assert cleaned == []
