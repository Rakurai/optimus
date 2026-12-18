"""What a directed execution leaves in Git, read with plain ``git`` and no ``clo`` command, plus
two guards the behavioral tests cannot reach: competing claims and a platform that reports a file
outside its output leaf.

The iteration is on the ordinary branch ``clo/directed/<iteration id>``. Its tip holds
``iteration.json``; the first commit is the claim made before dispatch, with all three identities
in its message.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.core import git_ops
from clo.core.directed import DirectedError, review, run
from clo.models.evaluation import ExecutionConfig
from tests.directed_support import Cli, Scratch, grant_for, make_project, sha256
from tests.reference_platform.project import REQUEST, ReferenceProject, git
from tests.reference_platform.refplatform import ReferenceAdapter

PREFIX = "refs/heads/clo/directed/"


@pytest.fixture
def world(tmp_path: Path) -> tuple[ReferenceProject, Scratch, Cli]:
    return make_project(tmp_path)


def _iteration_refs(root: Path) -> list[str]:
    listing = git(root, "for-each-ref", "--format=%(refname)", PREFIX)
    return [line for line in listing.splitlines() if line]


def _document(root: Path, ref: str) -> dict:
    return json.loads(git(root, "show", f"{ref}:iteration.json"))


class TestRetainedRecord:
    def test_success_keeps_a_claim_before_the_result_on_an_ordinary_branch(
        self, world: tuple[ReferenceProject, Scratch, Cli]
    ) -> None:
        project, scratch, cli = world
        review_doc = cli.review(REQUEST).json()
        ran = cli.run(review_doc, grant_for(review_doc), "op-git").json()

        [ref] = _iteration_refs(project.root)
        assert ref == PREFIX + ran["iteration_id"]
        [claim, result] = git(project.root, "log", "--reverse", "--format=%H", ref).splitlines()
        message = git(project.root, "log", "-1", "--format=%B", claim)
        [attempt] = ran["attempts"]
        for identity in ("op-git", ran["iteration_id"], attempt["attempt_id"]):
            assert identity in message
        assert _document(project.root, claim)["outcome"] == "uncertain"
        recorded = _document(project.root, ref)
        assert recorded["outcome"] == "succeeded"
        assert git(project.root, "rev-parse", f"{result}^") == claim
        [out] = [f for f in recorded["attempts"][0]["files"] if f["path"].endswith("out.txt")]
        assert out["sha256"] == sha256((project.root / out["path"]).read_bytes())
        assert git(project.root, "rev-parse", "HEAD") == project.tip

    def test_an_unanswered_submission_is_retained_as_uncertain(
        self, world: tuple[ReferenceProject, Scratch, Cli]
    ) -> None:
        project, scratch, cli = world
        review_doc = cli.review(REQUEST).json()

        died = cli.run(review_doc, grant_for(review_doc), "op-dead", fault="die_after_submit")

        assert died.code != 0
        [ref] = _iteration_refs(project.root)
        recorded = _document(project.root, ref)
        [attempt] = recorded["attempts"]
        [job] = scratch.submissions()
        assert recorded["outcome"] == attempt["outcome"] == "uncertain"
        assert attempt["attempt_id"] == job["token"]
        assert attempt["files"] == []
        assert git(project.root, "rev-list", "--count", ref) == "1"


class TestCompetingClaims:
    def test_a_second_claim_of_a_taken_branch_or_a_moved_tip_changes_nothing(
        self, world: tuple[ReferenceProject, Scratch, Cli]
    ) -> None:
        project, _, _ = world
        head, status = git(project.root, "rev-parse", "HEAD"), git(project.root, "status", "-s")
        first = git_ops.commit_record(
            branch="clo/directed/x", files={"a": b"1"}, message="one", tip=None, cwd=project.root
        )

        with pytest.raises(git_ops.RecordConflictError):
            git_ops.commit_record(
                branch="clo/directed/x", files={"a": b"2"}, message="two", tip=None, cwd=project.root
            )
        advanced = git_ops.commit_record(
            branch="clo/directed/x", files={"a": b"3"}, message="three", tip=first, cwd=project.root
        )
        with pytest.raises(git_ops.RecordConflictError):
            git_ops.commit_record(
                branch="clo/directed/x", files={"a": b"4"}, message="four", tip=first, cwd=project.root
            )

        assert git_ops.read_record("clo/directed/x", "a", cwd=project.root) == b"3"
        assert git(project.root, "rev-parse", "refs/heads/clo/directed/x") == advanced
        assert (git(project.root, "rev-parse", "HEAD"), git(project.root, "status", "-s")) == (
            head,
            status,
        )


class _WanderingAdapter(ReferenceAdapter):
    """Reports a file that lies outside the output leaf it claimed."""

    def execute(
        self, candidate_dir: Path, project_dir: Path, config: ExecutionConfig
    ) -> dict[str, object]:
        report = super().execute(candidate_dir, project_dir, config)
        report["files"] = [*report["files"], "NOTES.md"]  # type: ignore[misc]
        return report


class TestOutputOutsideTheLeaf:
    def test_a_reported_file_outside_the_claimed_leaf_is_not_trusted_as_success(
        self,
        world: tuple[ReferenceProject, Scratch, Cli],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        project, scratch, _ = world
        monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))
        load = lambda _manifest: _WanderingAdapter()  # noqa: E731
        reviewed = review(project.root, project.base, REQUEST, load).model_dump(mode="json")

        done = run(project.root, reviewed, grant_for(reviewed), "op-wander", load)

        [attempt] = done.attempts
        assert done.outcome == attempt.outcome == "failed"
        assert attempt.detail is not None and "outside" in attempt.detail
        assert {Path(f.path).name for f in attempt.files} == {"out.txt", "settings.json", "trace.txt"}
        assert len(scratch.submissions()) == 1


def test_a_platform_that_cannot_execute_is_refused_before_anything_is_retained(
    world: tuple[ReferenceProject, Scratch, Cli], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, scratch, _ = world
    monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))

    class ReviewOnly:
        platform_config_schema = None
        platform_policy_schema = None
        apply_request = ReferenceAdapter.apply_request
        validate_candidate = ReferenceAdapter.validate_candidate
        plan_execution = ReferenceAdapter.plan_execution

    load = lambda _manifest: ReviewOnly()  # type: ignore[arg-type,return-value]  # noqa: E731
    reviewed = review(project.root, project.base, REQUEST, load).model_dump(mode="json")

    with pytest.raises(DirectedError) as refused:
        run(project.root, reviewed, grant_for(reviewed), "op-review-only", load)

    assert refused.value.code == "DIRECTED_UNSUPPORTED"
    assert _iteration_refs(project.root) == []
    assert scratch.submissions() == []
