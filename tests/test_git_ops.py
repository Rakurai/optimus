from __future__ import annotations

from pathlib import Path

import git
import pytest

from clo.core.experiment_history import parse_commit_message
from clo.core.git_ops import (
    BranchMovedError,
    branch_tip,
    commit_abandoned,
    commit_experiment,
    get_diff_stat,
    get_diff_text,
    get_experiment_log,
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
        ):
            assert line in message
        assert "CLO-Schema" not in message
        assert "CLO-Goal" not in message and "CLO-Baseline" not in message
        assert "Result:\nf1: 0.6\ng: 2.0" in message
        before, after = read_metrics_envelope(message) or ({}, {})
        assert (before, after) == ({}, {"f1": 0.6, "g": 2.0})


    def test_section_like_narrative_lines_round_trip_exactly(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        hypothesis = "Result:\nkeep rows ordered\n\nLesson:\n\\Lesson:\nHypothesis:  \nend"
        lesson = "Lesson:\nfirst\n\n\\Result:\nlast line"
        _try(git_repo, hypothesis=hypothesis, lesson=lesson, metrics_after={"f1": 0.6})
        (record,) = get_experiment_log(BRANCH, cwd=git_repo)
        assert record.hypothesis == hypothesis
        assert record.lesson == lesson

    def test_a_cause_section_like_line_in_narrative_round_trips_exactly(
        self, git_repo: Path
    ) -> None:
        create_branch(BRANCH, cwd=git_repo)
        hypothesis = "a\nCause:\nb\n\\Cause:\nc"
        _try(git_repo, hypothesis=hypothesis, metrics_after={"f1": 0.6})
        (record,) = get_experiment_log(BRANCH, cwd=git_repo)
        assert record.hypothesis == hypothesis

    def test_a_long_multi_line_request_is_kept_whole(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        request = "Lower CFG to 5\nResult:\n" + "keep the sampler as it is\n" * 300 + "END-OF-REQUEST"
        assert len(request) > 4000
        _try(git_repo, instruction=request)
        (record,) = get_experiment_log(BRANCH, cwd=git_repo)
        assert record.request == request

    def test_evaluator_feedback_round_trips_with_section_like_lines(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        feedback = "Result:\nscore fell\n\n\\Lesson:\nHypothesis:  \n" + "z" * 9000 + "\nEND"
        _try(git_repo, hypothesis="h", lesson="L", evaluator_feedback=feedback)
        (record,) = get_experiment_log(BRANCH, cwd=git_repo)
        assert record.evaluator_feedback == feedback
        assert (record.hypothesis, record.lesson) == ("h", "L")

    def test_a_try_without_feedback_records_none(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        _try(git_repo)
        (record,) = get_experiment_log(BRANCH, cwd=git_repo)
        assert record.evaluator_feedback == ""


class TestCommitAbandoned:
    def test_an_abandoned_marker_carries_no_format_version(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        sha = commit_abandoned(
            run_id="r", experiment_id="exp-001", reason="repair_burnout",
            branch=BRANCH, tip=_tip(git_repo), cwd=git_repo,
        )
        message = str(git.Repo(git_repo).commit(sha).message)
        assert "CLO-Abandoned: repair_burnout" in message
        assert "CLO-Schema" not in message

    def test_the_request_and_the_cause_round_trip_with_the_reason_and_counts(
        self, git_repo: Path
    ) -> None:
        create_branch(BRANCH, cwd=git_repo)
        request = "Lower CFG to 5\n" + "and keep going\n" * 300 + "END-OF-REQUEST"
        cause = "surfaces/a.yaml: Invalid YAML\nResult:\n\\Lesson:\nsecond line"
        sha = commit_abandoned(
            run_id="r", experiment_id="exp-001", reason="check_burnout", stage="check",
            hypothesis="h", attempts=3, instruction=request, cause=cause,
            branch=BRANCH, tip=_tip(git_repo), cwd=git_repo,
        )
        record = parse_commit_message(str(git.Repo(git_repo).commit(sha).message), sha=sha)
        assert record is not None and record.outcome == "abandoned"
        assert (record.request, record.abandon_cause) == (request, cause)
        assert (record.abandon_reason, record.abandon_attempts, record.hypothesis) == (
            "check_burnout", 3, "h"
        )

    def test_a_marker_without_a_cause_records_none(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        sha = commit_abandoned(
            run_id="r", experiment_id="exp-001", reason="repair_burnout",
            branch=BRANCH, tip=_tip(git_repo), cwd=git_repo,
        )
        record = parse_commit_message(str(git.Repo(git_repo).commit(sha).message), sha=sha)
        assert record is not None and (record.abandon_cause, record.request) == ("", "")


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


    def test_another_branch_is_never_dirty(self, git_repo: Path) -> None:
        create_branch_ref("other", at=_tip(git_repo, current_branch(cwd=git_repo)), cwd=git_repo)
        (git_repo / "README.md").write_text("edited\n")
        refuse_dirty_checkout("other", cwd=git_repo)




class TestEvaluatedTree:
    """The recorded tree is the executed surface, and the Check diff sees every addition."""

    def test_the_snapshot_follows_additions_and_deletions_of_declared_paths_only(
        self, git_repo: Path
    ) -> None:
        (git_repo / "surface.txt").write_text("old\n")
        (git_repo / "gone.txt").write_text("bye\n")
        add_and_commit("surface", cwd=git_repo)
        parent = git.Repo(git_repo).head.commit.hexsha
        (git_repo / "surface.txt").write_text("new\n")
        (git_repo / "gone.txt").unlink()
        (git_repo / "added.txt").write_text("hello\n")
        (git_repo / "unrelated.txt").write_text("not declared\n")
        (git_repo / "clo" / "output").mkdir(parents=True)
        (git_repo / "clo" / "output" / "render.bin").write_text("output\n")

        tree = snapshot_surface(
            git_repo, ["surface.txt", "gone.txt", "added.txt"], parent=parent
        )

        names = git.Repo(git_repo).git.ls_tree("-r", "--name-only", tree).splitlines()
        assert sorted(names) == ["README.md", "added.txt", "surface.txt"]
        assert git.Repo(git_repo).git.show(f"{tree}:surface.txt") == "new"

    def test_the_check_diff_includes_an_untracked_added_file_but_not_run_output(
        self, git_repo: Path
    ) -> None:
        (git_repo / "added.txt").write_text("hello\n")
        (git_repo / "clo" / "output").mkdir(parents=True)
        (git_repo / "clo" / "output" / "render.bin").write_text("output\n")

        assert get_diff_stat(cwd=git_repo) == ["added.txt"]
        assert "+hello" in get_diff_text(cwd=git_repo)
