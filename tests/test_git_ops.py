from __future__ import annotations

from pathlib import Path

import git
import pytest

from clo.core.experiment_history import parse_commit_message
from clo.core.git_ops import (
    BranchMovedError,
    DirtyCheckoutError,
    GitError,
    branch_exists,
    branch_tip,
    commit_abandoned,
    commit_experiment,
    generate_run_id,
    get_commit_diff,
    get_diff_stat,
    get_experiment_log,
    get_goal_history,
    get_recent_cards,
    read_blob,
    refuse_dirty_checkout,
    snapshot_surface,
)
from clo.core.metrics_envelope import read as read_metrics_envelope
from tests.git_helpers import (
    add_and_commit,
    commit_tree_to_branch,
    create_branch,
    create_branch_ref,
    current_branch,
)

BRANCH = "try/run-test"


def _tip(repo: Path, branch: str = BRANCH) -> str:
    return branch_tip(branch, cwd=repo)


def _try(repo: Path, branch: str = BRANCH, **kwargs: object) -> str:
    """Record a measured try on ``branch`` at its current tip."""
    tip = _tip(repo, branch)
    fields: dict[str, object] = {
        "run_id": "run-1",
        "experiment_id": "exp-001",
        "hypothesis": "h",
        "primary_metric": "f1",
        "primary_after": 0.6,
        "branch": branch,
        "tip": tip,
        "tree": str(git.Repo(repo).commit(tip).tree.hexsha),
        "cwd": repo,
    }
    return commit_experiment(**{**fields, **kwargs})  # type: ignore[arg-type]


class TestBranchOps:
    def test_create_and_check_branch(self, git_repo: Path) -> None:
        create_branch("feature/test", cwd=git_repo)
        assert current_branch(cwd=git_repo) == "feature/test"
        assert branch_exists("feature/test", cwd=git_repo)

    def test_branch_not_exists(self, git_repo: Path) -> None:
        assert not branch_exists("nonexistent", cwd=git_repo)

    def test_run_ids_are_timestamps(self) -> None:
        assert generate_run_id().startswith("run-")


class TestDiff:
    def test_diff_stat_with_changes(self, git_repo: Path) -> None:
        (git_repo / "new_file.txt").write_text("hello")
        baseline = _tip(git_repo, current_branch(cwd=git_repo))
        add_and_commit("add file", cwd=git_repo)
        assert "new_file.txt" in get_diff_stat(cwd=git_repo, baseline=baseline)

    def test_diff_stat_no_changes(self, git_repo: Path) -> None:
        baseline = _tip(git_repo, current_branch(cwd=git_repo))
        assert get_diff_stat(cwd=git_repo, baseline=baseline) == []

    def test_commit_diff_is_the_patch_against_the_first_parent(self, git_repo: Path) -> None:
        (git_repo / "file.txt").write_text("content")
        sha = add_and_commit("add file", cwd=git_repo)
        assert "+content" in get_commit_diff(sha, cwd=git_repo)

    def test_the_diff_of_a_root_commit_is_empty(self, git_repo: Path) -> None:
        root = git.Repo(git_repo).git.rev_list("--max-parents=0", "HEAD")
        assert get_commit_diff(root, cwd=git_repo) == ""


class TestCommitExperiment:
    def test_a_change_card_has_the_change_subject_and_trailers(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        sha = _try(
            git_repo,
            instruction="Lower CFG to 5\nand more",
            metrics_after={"f1": 0.6, "g": 2.0},
            check_retries=1,
            repairs=0,
            constraints={"c": "passed"},
            evidence_ref="out/e",
            lesson="L",
            output_subpath="run-1/exp-001/attempt-001",
        )
        message = str(git.Repo(git_repo).commit(sha).message)
        assert message.startswith("clo-change: Lower CFG to 5\n")
        record = parse_commit_message(message)
        assert record is not None and record.request == "Lower CFG to 5\nand more"
        for line in (
            "CLO-Run: run-1",
            "CLO-Outcome: measured",
            "CLO-Primary-After: 0.6",
            "CLO-Check-Retries: 1",
            "CLO-Constraint: c=passed",
            "CLO-Evidence: out/e",
            "CLO-Output-Dir: run-1/exp-001/attempt-001",
            "CLO-Schema: 2",
        ):
            assert line in message
        assert "CLO-Goal" not in message and "CLO-Baseline" not in message
        assert "Result:\nf1: 0.6\ng: 2.0" in message
        before, after = read_metrics_envelope(message) or ({}, {})
        assert (before, after) == ({}, {"f1": 0.6, "g": 2.0})

    def test_an_experiment_try_carries_the_goal(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        sha = _try(git_repo, hypothesis="Preserve row order", goal="abc123")
        message = str(git.Repo(git_repo).commit(sha).message)
        assert message.startswith("clo-exp: Preserve row order")
        assert "CLO-Goal: abc123" in message

    def test_a_try_without_a_primary_is_unscored_and_keeps_its_metrics(
        self, git_repo: Path
    ) -> None:
        create_branch(BRANCH, cwd=git_repo)
        sha = _try(git_repo, primary_after=None, metrics_after={"g": 1.0}, evidence_ref="e")
        message = str(git.Repo(git_repo).commit(sha).message)
        assert "CLO-Outcome: unscored" in message
        assert "CLO-Primary-After" not in message
        (record,) = get_experiment_log(BRANCH, cwd=git_repo)
        assert (record.outcome, record.primary_after) == ("unscored", None)
        assert record.metrics_after == {"g": 1.0}
        assert not record.eligible

    def test_section_like_narrative_lines_round_trip_exactly(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        hypothesis = "Result:\nkeep rows ordered\n\nLesson:\n\\Lesson:\nHypothesis:  \nend"
        lesson = "Lesson:\nfirst\n\n\\Result:\nlast line"
        _try(git_repo, hypothesis=hypothesis, lesson=lesson, metrics_after={"f1": 0.6})
        (record,) = get_experiment_log(BRANCH, cwd=git_repo)
        assert record.hypothesis == hypothesis
        assert record.lesson == lesson

    def test_it_commits_exactly_the_given_tree(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        (git_repo / "surface.txt").write_text("evaluated")
        (git_repo / "stray.txt").write_text("unrelated")
        tree = snapshot_surface(git_repo, ["surface.txt"], parent="HEAD")
        (git_repo / "surface.txt").unlink()

        sha = _try(git_repo, tree=tree)

        commit = git.Repo(git_repo).commit(sha)
        assert commit.tree.hexsha == tree
        assert "stray.txt" not in [b.path for b in commit.tree.traverse()]


class TestCommitAbandoned:
    def test_the_marker_is_empty_and_records_the_idea_reason_and_stage(
        self, git_repo: Path
    ) -> None:
        create_branch(BRANCH, cwd=git_repo)
        (git_repo / "stray.txt").write_text("unrelated")
        tip = _tip(git_repo)
        tip_tree = git.Repo(git_repo).commit(tip).tree.hexsha

        sha = commit_abandoned(
            run_id="r",
            experiment_id="exp-004",
            reason="check_burnout",
            stage="check",
            hypothesis="Try a wider net",
            attempts=3,
            goal="g1",
            branch=BRANCH,
            tip=tip,
            cwd=git_repo,
        )

        commit = git.Repo(git_repo).commit(sha)
        assert commit.tree.hexsha == tip_tree
        assert commit.parents[0].hexsha == tip
        message = str(commit.message)
        assert message.startswith("clo-abandoned: exp-004 (check_burnout)")
        for line in ("Hypothesis:\nTry a wider net", "CLO-Abandoned: check_burnout",
                     "CLO-Stage: check", "CLO-Attempts: 3", "CLO-Goal: g1"):
            assert line in message
        (record,) = get_experiment_log(BRANCH, cwd=git_repo)
        assert (record.outcome, record.hypothesis, record.abandon_stage) == (
            "abandoned", "Try a wider net", "check"
        )


class TestBranchMoves:
    def test_a_branch_that_is_not_checked_out_moves_without_touching_the_checkout(
        self, git_repo: Path
    ) -> None:
        create_branch_ref("run-branch", at=_tip(git_repo, current_branch(cwd=git_repo)), cwd=git_repo)
        head_before = git.Repo(git_repo).head.commit.hexsha

        sha = _try(git_repo, "run-branch")

        assert _tip(git_repo, "run-branch") == sha
        assert git.Repo(git_repo).head.commit.hexsha == head_before
        assert not git.Repo(git_repo).git.status("--porcelain")

    def test_a_clean_checked_out_branch_follows_the_commit(self, git_repo: Path) -> None:
        branch = current_branch(cwd=git_repo)
        sha = _try(git_repo, branch)
        assert git.Repo(git_repo).head.commit.hexsha == sha

    def test_a_branch_that_moved_after_its_tip_was_read_is_not_overwritten(
        self, git_repo: Path
    ) -> None:
        create_branch_ref("run-branch", at=_tip(git_repo, current_branch(cwd=git_repo)), cwd=git_repo)
        stale = _tip(git_repo, "run-branch")
        tree = git.Repo(git_repo).commit(stale).tree.hexsha
        moved = commit_tree_to_branch(
            tree=tree, message="concurrent", branch="run-branch", parent=stale, cwd=git_repo
        )

        with pytest.raises(BranchMovedError):
            commit_abandoned(
                run_id="r", experiment_id="exp-001", reason="repair_burnout",
                branch="run-branch", tip=stale, cwd=git_repo,
            )
        assert _tip(git_repo, "run-branch") == moved


class TestRefuseDirtyCheckout:
    def test_a_checked_out_branch_with_changes_is_refused(self, git_repo: Path) -> None:
        (git_repo / "README.md").write_text("edited\n")
        with pytest.raises(DirtyCheckoutError):
            refuse_dirty_checkout(current_branch(cwd=git_repo), cwd=git_repo)

    def test_untracked_files_count(self, git_repo: Path) -> None:
        (git_repo / "new.txt").write_text("x")
        with pytest.raises(DirtyCheckoutError):
            refuse_dirty_checkout(current_branch(cwd=git_repo), cwd=git_repo)

    def test_run_output_and_worktrees_are_not_work(self, git_repo: Path) -> None:
        (git_repo / "clo" / "output").mkdir(parents=True)
        (git_repo / "clo" / "output" / "x").write_text("x")
        (git_repo / ".clo-worktrees").mkdir()
        (git_repo / ".clo-worktrees" / "run.lock").write_text("")
        refuse_dirty_checkout(current_branch(cwd=git_repo), cwd=git_repo)

    def test_another_branch_is_never_dirty(self, git_repo: Path) -> None:
        create_branch_ref("other", at=_tip(git_repo, current_branch(cwd=git_repo)), cwd=git_repo)
        (git_repo / "README.md").write_text("edited\n")
        refuse_dirty_checkout("other", cwd=git_repo)


class TestHistoryReaders:
    def test_goal_history_is_the_unbroken_run_of_tries_with_that_goal(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        _try(git_repo, experiment_id="exp-001", goal="old")
        _try(git_repo, experiment_id="exp-002", goal="new")
        _try(git_repo, experiment_id="exp-003", instruction="a change")
        _try(git_repo, experiment_id="exp-004", goal="new")
        _try(git_repo, experiment_id="exp-005", goal="new")

        found = get_goal_history(BRANCH, "new", cwd=git_repo)

        assert [r.experiment_id for r in found] == ["exp-004", "exp-005"]
        assert get_goal_history(BRANCH, "old", cwd=git_repo) == []

    def test_recent_cards_are_the_latest_ones_of_any_kind(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        for n in range(1, 5):
            _try(git_repo, experiment_id=f"exp-{n:03d}", goal="g")
            add_and_commit("not a card", cwd=git_repo)  # a plain commit on the checked-out branch
        found = get_recent_cards(BRANCH, 3, cwd=git_repo)
        assert [r.experiment_id for r in found] == ["exp-002", "exp-003", "exp-004"]

    def test_the_log_of_a_missing_branch_is_empty(self, git_repo: Path) -> None:
        assert get_experiment_log("nonexistent", cwd=git_repo) == []

    def test_read_blob(self, git_repo: Path) -> None:
        assert read_blob("HEAD", "README.md", cwd=git_repo) == b"# Test\n"
        assert read_blob("HEAD", "missing", cwd=git_repo) is None
