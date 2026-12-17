"""``clo optimize`` refuses to start on unsaved surface edits (R1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.core.git_ops import get_experiment_log
from tests.git_record_support import (
    caller_state,
    experiment_branch,
    git,
    seed_plugin,
    steps,
    worktree_paths,
)
from tests.run_start_support import optimize_cli, run_branches, stderr_error

DIRTY_FILE = "surfaces/sampler.yaml"


def _dirty_modified(repo: Path) -> None:
    steps(18)(repo)


def _dirty_untracked(repo: Path) -> None:
    (repo / "surfaces" / "new.yaml").write_text("added: true\n")


def _dirty_deleted(repo: Path) -> None:
    (repo / "surfaces" / "extra.yaml").unlink()


def _dirty_staged(repo: Path) -> None:
    steps(18)(repo)
    git("add", DIRTY_FILE, cwd=repo)


DIRTY = {
    "modified": (_dirty_modified, "surfaces/sampler.yaml"),
    "untracked": (_dirty_untracked, "surfaces/new.yaml"),
    "deleted": (_dirty_deleted, "surfaces/extra.yaml"),
    "staged": (_dirty_staged, "surfaces/sampler.yaml"),
}


class TestADirtySurfaceStopsTheRunBeforeAnythingIsRecorded:
    @pytest.mark.parametrize("kind", sorted(DIRTY))
    def test_exit_status_error_code_and_the_paths_are_reported(
        self, tmp_path: Path, kind: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        make_dirty, path = DIRTY[kind]
        make_dirty(plugin.repo)

        done = optimize_cli(plugin, {"exp-001": [steps(7)]}, "--run-id", "run-d", "-o", "json")

        assert done.exit_code == 1
        error = stderr_error(done)
        assert error["code"] == "DIRTY_SURFACE"
        assert path in str(error["message"])
        assert error["details"] == {"paths": [path]}

    def test_text_output_names_the_path(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        _dirty_modified(plugin.repo)

        done = optimize_cli(plugin, {"exp-001": [steps(7)]}, "--run-id", "run-d")

        assert done.exit_code == 1
        assert DIRTY_FILE in done.stderr

    def test_every_dirty_path_is_named_once_in_sorted_order(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        _dirty_untracked(plugin.repo)
        _dirty_modified(plugin.repo)

        done = optimize_cli(plugin, {"exp-001": [steps(7)]}, "--run-id", "run-d", "-o", "json")

        assert stderr_error(done)["details"] == {
            "paths": ["surfaces/new.yaml", "surfaces/sampler.yaml"]
        }

    def test_nothing_is_recorded_and_the_checkout_is_untouched(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        _dirty_modified(plugin.repo)
        before = caller_state(plugin)

        done = optimize_cli(plugin, {"exp-001": [steps(7)]}, "--run-id", "run-d")

        assert done.exit_code == 1
        assert run_branches(plugin) == []
        assert caller_state(plugin) == before
        assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
        assert plugin.evaluated_dirs() == []
        assert done.stdout == ""

    def test_an_existing_run_is_not_continued_over_a_dirty_surface(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        first = optimize_cli(plugin, {"exp-001": [steps(7)]}, "--run-id", "run-d")
        assert first.exit_code == 0
        tip = git("rev-parse", experiment_branch("run-d"), cwd=plugin.repo)
        _dirty_modified(plugin.repo)

        done = optimize_cli(plugin, {"exp-002": [steps(5)]}, "--run-id", "run-d", "-o", "json")

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "DIRTY_SURFACE"
        assert git("rev-parse", experiment_branch("run-d"), cwd=plugin.repo) == tip


class TestEditsThatAreNotOnTheSurfaceDoNotBlockTheRun:
    def test_an_uncommitted_edit_outside_the_surface_and_an_ignored_file_in_it_run_normally(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        (plugin.repo / ".gitignore").write_text("surfaces/scratch.tmp\n")
        git("add", ".gitignore", cwd=plugin.repo)
        git("commit", "--quiet", "-m", "ignore scratch", cwd=plugin.repo)
        (plugin.repo / "plugin" / "run.py").write_text("print('edited, not committed')\n")
        (plugin.repo / "NOTES.txt").write_text("untracked note\n")
        (plugin.repo / "surfaces" / "scratch.tmp").write_text("ignored\n")

        done = optimize_cli(plugin, {"exp-001": [steps(7)]}, "--run-id", "run-ok")

        assert done.exit_code == 0, done.stderr
        records = get_experiment_log(experiment_branch("run-ok"), cwd=plugin.repo)
        assert [r.experiment_id for r in records] == ["exp-001"]
        assert (plugin.repo / "plugin" / "run.py").read_text() == "print('edited, not committed')\n"
