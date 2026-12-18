"""What a directed execution leaves in Git, read with plain ``git`` and no ``clo`` command, plus
two guards the behavioral tests cannot reach: competing claims and a platform that reports a file
outside its output leaf.

The iteration is on the ordinary branch ``clo/directed/<iteration id>``. Its tip holds
``iteration.json``; the first commit is the claim made before dispatch, with all three identities
in its message.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from clo.core import git_ops
from clo.core.directed import DirectedError, review, run
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from tests.directed_support import Cli, Repo, Scratch, grant_for, make_project, sha256
from tests.reference_platform.project import OTHER_REQUEST, REQUEST, ReferenceProject, git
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
        project, _, cli = world
        review_doc = cli.review(REQUEST).json()
        ran = cli.run(review_doc, grant_for(review_doc), "op-git").json()

        [ref] = _iteration_refs(project.root)
        assert ref == PREFIX + ran["iteration_id"]
        claim = git(project.root, "rev-list", "--max-parents=0", ref)
        result = git(project.root, "rev-parse", ref)
        assert claim != result
        git(project.root, "merge-base", "--is-ancestor", claim, result)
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
        assert git(project.root, "rev-parse", ref) == git(
            project.root, "rev-list", "--max-parents=0", ref
        )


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

    def run(self, plugin_dir: Path, manifest: object, config: ExecutionConfig) -> RunnerOutput:
        output = super().run(plugin_dir, manifest, config)
        facts = output.execution
        assert facts is not None
        wandering = facts.model_copy(update={"files": [*facts.files, "NOTES.md"]})
        return output.model_copy(update={"execution": wandering})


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
        assert {Path(f.path).name for f in attempt.files} == {
            "out.txt", "settings.json", "trace.txt", ".reference-journal.json"
        }
        assert len(scratch.submissions()) == 1


def test_a_review_whose_setting_differs_only_in_type_is_not_the_one_the_request_produces(
    world: tuple[ReferenceProject, Scratch, Cli], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, scratch, _ = world
    monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))
    load = lambda _manifest: ReferenceAdapter()  # noqa: E731
    reviewed = review(project.root, project.base, REQUEST, load).model_dump(mode="json")
    steps = reviewed["settings"]["sampler.steps"]
    assert type(steps) is int
    reviewed["settings"]["sampler.steps"] = float(steps)

    with pytest.raises(DirectedError) as refused:
        run(project.root, reviewed, grant_for(reviewed), "op-typed", load)

    assert refused.value.code == "REVIEW_TAMPERED"
    assert _iteration_refs(project.root) == []
    assert scratch.submissions() == []


def test_a_platform_that_cannot_execute_is_refused_before_anything_is_retained(
    world: tuple[ReferenceProject, Scratch, Cli], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, scratch, _ = world
    monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))

    class ReviewOnly:
        platform_config_schema = None
        platform_policy_schema = None
        apply_request = ReferenceAdapter.apply_request
        prepare = ReferenceAdapter.prepare

    load = lambda _manifest: ReviewOnly()  # type: ignore[arg-type,return-value]  # noqa: E731
    reviewed = review(project.root, project.base, REQUEST, load).model_dump(mode="json")

    with pytest.raises(DirectedError) as refused:
        run(project.root, reviewed, grant_for(reviewed), "op-review-only", load)

    assert refused.value.code == "DIRECTED_UNSUPPORTED"
    assert _iteration_refs(project.root) == []
    assert scratch.submissions() == []


def _operation_ids(operation: str) -> tuple[str, str]:
    iteration = "iter-" + sha256(operation.encode())[:16]
    return iteration, f"{iteration}-attempt-001"


def _leaf(root: Path, operation: str) -> Path:
    iteration, attempt = _operation_ids(operation)
    return root / "clo" / "output" / iteration / attempt


def _clone(project: ReferenceProject, target: Path) -> ReferenceProject:
    """A fresh clone with the ignored input bytes copied in, as an operator would."""
    subprocess.run(
        ["git", "clone", "--quiet", str(project.root), str(target)],
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull},
    )
    git(target, "config", "user.name", "Reference")
    git(target, "config", "user.email", "reference@example.invalid")
    (target / "inputs").mkdir()
    shutil.copy(project.root / "inputs" / "source.txt", target / "inputs" / "source.txt")
    return ReferenceProject(root=target, base=project.base, tip=project.tip)


def _statuses(document: dict) -> set[str]:
    return {f["status"] for attempt in document["attempts"] for f in attempt["files"]}


def _without_file_status(document: dict) -> dict:
    """The record with only each retained file's currently-verified status removed."""
    def stripped(files: list[dict]) -> list[dict]:
        return [{k: v for k, v in f.items() if k != "status"} for f in files]

    return {
        **document,
        "attempts": [{**a, "files": stripped(a["files"])} for a in document["attempts"]],
    }


class TestRecordsFromOtherRefs:
    def test_a_fresh_clone_replays_a_recorded_operation_without_submitting_or_writing(
        self, world: tuple[ReferenceProject, Scratch, Cli], tmp_path: Path
    ) -> None:
        project, scratch, cli = world
        review_doc = cli.review(REQUEST).json()
        grant = grant_for(review_doc)
        first = cli.run(review_doc, grant, "op-clone").json()
        clone = _clone(project, tmp_path / "clone")
        before = Repo.capture(clone.root)

        again = Cli(clone, scratch).run(review_doc, grant, "op-clone").json()

        assert _statuses(first) == {"verified"}
        assert _statuses(again) == {"missing"}
        assert _without_file_status(again) == _without_file_status(first)
        assert len(scratch.submissions()) == 1
        after = Repo.capture(clone.root)
        assert before.undisturbed_by(after)
        assert after.refs == before.refs

    def test_a_clone_refuses_a_different_request_under_a_recorded_operation(
        self, world: tuple[ReferenceProject, Scratch, Cli], tmp_path: Path
    ) -> None:
        project, scratch, cli = world
        review_doc = cli.review(REQUEST).json()
        cli.run(review_doc, grant_for(review_doc), "op-clone").json()
        other = cli.review(OTHER_REQUEST).json()
        clone = _clone(project, tmp_path / "clone")

        refused = Cli(clone, scratch).run(other, grant_for(other), "op-clone")

        assert refused.refusal()["code"] == "OPERATION_REUSED"
        assert len(scratch.submissions()) == 1

    def test_records_are_read_from_local_then_origin_then_other_remotes(
        self, world: tuple[ReferenceProject, Scratch, Cli]
    ) -> None:
        project, _, _ = world
        root, branch = project.root, "clo/directed/iter-x"
        for remote in ("alpha", "origin"):
            git(root, "remote", "add", remote, str(root))
            made = git_ops.commit_record(
                branch=f"scratch/{remote}", files={"a": remote.encode()}, message=remote, tip=None, cwd=root
            )
            git(root, "update-ref", f"refs/remotes/{remote}/{branch}", made)
        assert git_ops.read_record(branch, "a", cwd=root) == b"origin"

        git(root, "update-ref", "-d", f"refs/remotes/origin/{branch}")
        assert git_ops.read_record(branch, "a", cwd=root) == b"alpha"

        git_ops.commit_record(branch=branch, files={"a": b"local"}, message="l", tip=None, cwd=root)
        assert git_ops.read_record(branch, "a", cwd=root) == b"local"

    def test_an_unreadable_remote_record_stops_the_run_instead_of_resubmitting(
        self, world: tuple[ReferenceProject, Scratch, Cli]
    ) -> None:
        project, scratch, cli = world
        review_doc = cli.review(REQUEST).json()
        iteration, _ = _operation_ids("op-bad")
        git(project.root, "remote", "add", "origin", str(project.root))
        git(project.root, "update-ref", f"refs/remotes/origin/clo/directed/{iteration}", project.tip)

        refused = cli.run(review_doc, grant_for(review_doc), "op-bad")

        assert refused.refusal()["code"] == "GIT_FAILED"
        assert scratch.submissions() == []

    def test_an_invalid_remote_record_stops_the_run_instead_of_resubmitting(
        self, world: tuple[ReferenceProject, Scratch, Cli]
    ) -> None:
        project, scratch, cli = world
        review_doc = cli.review(REQUEST).json()
        iteration, _ = _operation_ids("op-invalid")
        git(project.root, "remote", "add", "origin", str(project.root))
        made = git_ops.commit_record(
            branch="scratch/invalid",
            files={"iteration.json": b"{}"},
            message="not an iteration",
            tip=None,
            cwd=project.root,
        )
        git(project.root, "update-ref", f"refs/remotes/origin/clo/directed/{iteration}", made)

        refused = cli.run(review_doc, grant_for(review_doc), "op-invalid")

        assert refused.refusal()["code"] == "RECORD_INVALID"
        assert scratch.submissions() == []


def _occupy_with_media(leaf: Path, _scratch: Scratch) -> Path:
    leaf.mkdir(parents=True)
    (leaf / "theirs.txt").write_text("someone else's output\n")
    return leaf


def _occupy_empty(leaf: Path, _scratch: Scratch) -> Path:
    leaf.mkdir(parents=True)
    return leaf


def _occupy_with_link(leaf: Path, scratch: Scratch) -> Path:
    elsewhere = scratch.root / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "theirs.txt").write_text("someone else's output\n")
    leaf.parent.mkdir(parents=True)
    leaf.symlink_to(elsewhere)
    return elsewhere


def _occupy_with_dangling_link(leaf: Path, scratch: Scratch) -> Path:
    leaf.parent.mkdir(parents=True)
    leaf.symlink_to(scratch.root / "nowhere")
    return leaf


def _snapshot(path: Path) -> list[tuple[str, str, bytes | str | None]]:
    if path.is_symlink():
        return [(str(path), "link", os.readlink(path))]
    found: list[tuple[str, str, bytes | str | None]] = [(str(path), "dir", None)]
    for item in sorted(path.rglob("*")) if path.is_dir() else []:
        found.append((str(item), "file", item.read_bytes() if item.is_file() else None))
    return found


@pytest.mark.parametrize(
    "occupy",
    [_occupy_with_media, _occupy_empty, _occupy_with_link, _occupy_with_dangling_link],
    ids=["media", "empty", "symlink", "dangling-symlink"],
)
class TestOccupiedOutputLeaf:
    def test_is_refused_with_no_submission_and_nothing_of_theirs_retained(
        self,
        world: tuple[ReferenceProject, Scratch, Cli],
        occupy: object,
    ) -> None:
        project, scratch, cli = world
        review_doc = cli.review(REQUEST).json()
        grant = grant_for(review_doc)
        leaf = _leaf(project.root, "op-taken")
        theirs = occupy(leaf, scratch)  # type: ignore[operator]
        before = (_snapshot(leaf), _snapshot(theirs))

        refused = cli.run(review_doc, grant, "op-taken")

        assert refused.refusal()["code"] == "OUTPUT_CLAIMED"
        assert scratch.submissions() == []
        assert (_snapshot(leaf), _snapshot(theirs)) == before
        [ref] = _iteration_refs(project.root)
        [attempt] = _document(project.root, ref)["attempts"]
        assert (attempt["outcome"], attempt["submissions"], attempt["files"]) == (
            "not_submitted",
            [],
            [],
        )

        replayed = cli.run(review_doc, grant, "op-taken").json()
        assert replayed["outcome"] == "not_submitted"
        assert scratch.submissions() == []


class _RacingAdapter(ReferenceAdapter):
    """Someone else takes the leaf after Optimus looked and before the platform claims it."""

    def run(self, plugin_dir: Path, manifest: object, config: ExecutionConfig) -> RunnerOutput:
        assert config.output_dir is not None
        config.output_dir.mkdir(parents=True)
        (config.output_dir / "theirs.txt").write_text("someone else's output\n")
        return super().run(plugin_dir, manifest, config)


def test_a_claim_lost_to_a_racing_party_is_refused_and_their_output_is_not_reported(
    world: tuple[ReferenceProject, Scratch, Cli], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, scratch, _ = world
    monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))
    load = lambda _manifest: _RacingAdapter()  # noqa: E731
    reviewed = review(project.root, project.base, REQUEST, load).model_dump(mode="json")

    with pytest.raises(DirectedError) as refused:
        run(project.root, reviewed, grant_for(reviewed), "op-race", load)

    assert refused.value.code == "OUTPUT_CLAIMED"
    assert scratch.submissions() == []
    leaf = _leaf(project.root, "op-race")
    assert [p.name for p in leaf.iterdir()] == ["theirs.txt"]
    [ref] = _iteration_refs(project.root)
    [attempt] = _document(project.root, ref)["attempts"]
    assert (attempt["outcome"], attempt["files"]) == ("not_submitted", [])


class TestReopenFromRefsAndMedia:
    def test_a_fresh_clone_lists_and_shows_a_retained_iteration_without_writing(
        self, world: tuple[ReferenceProject, Scratch, Cli], tmp_path: Path
    ) -> None:
        project, scratch, cli = world
        review_doc = cli.review(REQUEST).json()
        ran = cli.run(review_doc, grant_for(review_doc), "op-clone").json()
        clone = _clone(project, tmp_path / "clone")
        elsewhere = Cli(clone, scratch)
        before = Repo.capture(clone.root)

        listed = json.loads(elsewhere("direct", "list", "-o", "json").stdout)
        shown = elsewhere.show(ran["iteration_id"]).json()

        assert [(i["iteration_id"], i["operation_id"], i["outcome"]) for i in listed] == [
            (ran["iteration_id"], "op-clone", "succeeded")
        ]
        assert listed[0]["parent"]["commit"] == project.base
        assert (shown["parent"], shown["requested"], shown["actual"]) == (
            ran["parent"],
            REQUEST,
            ran["actual"],
        )
        assert {f["status"] for f in shown["attempts"][0]["files"]} == {"missing"}
        assert [f["sha256"] for f in shown["attempts"][0]["files"]] == [
            f["sha256"] for f in ran["attempts"][0]["files"]
        ]
        assert len(scratch.submissions()) == 1
        assert before.undisturbed_by(Repo.capture(clone.root))
        assert Repo.capture(clone.root).refs == before.refs

    def test_an_unknown_iteration_and_an_unreadable_record_are_refused(
        self, world: tuple[ReferenceProject, Scratch, Cli]
    ) -> None:
        project, _, cli = world
        iteration, _ = _operation_ids("op-bad")
        git(project.root, "remote", "add", "origin", str(project.root))
        git(project.root, "update-ref", f"refs/remotes/origin/clo/directed/{iteration}", project.tip)

        assert cli.show("iter-0000000000000000").refusal()["code"] == "ITERATION_NOT_FOUND"
        assert cli.show("../etc").refusal()["code"] == "ITERATION_NOT_FOUND"
        assert cli.show(iteration).refusal()["code"] == "GIT_FAILED"
        assert cli("direct", "list", "-o", "json").refusal()["code"] == "GIT_FAILED"

    def test_a_link_in_place_of_retained_media_is_reported_changed_and_never_followed(
        self, world: tuple[ReferenceProject, Scratch, Cli]
    ) -> None:
        project, scratch, cli = world
        review_doc = cli.review(REQUEST).json()
        ran = cli.run(review_doc, grant_for(review_doc), "op-link").json()
        [out] = [f for f in ran["attempts"][0]["files"] if f["path"].endswith("out.txt")]
        [trace] = [f for f in ran["attempts"][0]["files"] if f["path"].endswith("trace.txt")]
        same_bytes = scratch.root / "outside.txt"
        same_bytes.write_bytes((project.root / out["path"]).read_bytes())
        (project.root / out["path"]).unlink()
        (project.root / out["path"]).symlink_to(same_bytes)
        moved = (project.root / trace["path"]).parent
        moved_to = scratch.root / "moved"
        shutil.move(moved, moved_to)
        moved.symlink_to(moved_to)

        shown = cli.show(ran["iteration_id"]).json()

        statuses = {Path(f["path"]).name: f["status"] for f in shown["attempts"][0]["files"]}
        assert statuses["out.txt"] == "changed"
        assert statuses["trace.txt"] == "changed"
        assert shown["outcome"] == "succeeded"

    @pytest.mark.parametrize(
        ("fault", "outcome", "words"),
        [("die_after_submit", "uncertain", "UNCERTAIN"), ("fail_with_partial", "failed", "FAILED")],
    )
    def test_unknown_and_failed_outcomes_read_the_same_in_both_formats(
        self, world: tuple[ReferenceProject, Scratch, Cli], fault: str, outcome: str, words: str
    ) -> None:
        project, _, cli = world
        review_doc = cli.review(REQUEST).json()
        cli.run(review_doc, grant_for(review_doc), "op-x", fault=fault)
        [iteration] = [r.rsplit("/", 1)[-1] for r in _iteration_refs(project.root)]

        as_json = cli.show(iteration).json()
        as_text = cli("direct", "show", "--iteration", iteration)

        assert as_json["outcome"] == outcome
        assert as_text.code == 0
        assert f"Outcome: {words}" in as_text.stdout
        assert f"Iteration: {iteration}" in as_text.stdout
        assert as_json["parent"]["commit"] in as_text.stdout
