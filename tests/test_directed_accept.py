"""Acceptance of a selected retained result from the installed CLI (#234, R1 to R4).

``clo direct accept`` advances ``refs/heads/main`` to the selected successful attempt's own
retained ``candidate_tree`` and ``clo direct receipt`` reads the publication back; the command
spelling is that of ``tests/directed_support.py``. Each case runs a real directed execution of the
reference platform in a temporary Git project, so the receipt, parent and tree are compared with
plain Git and the expected tree is worked out independently (``tree_after``). The platform ledger
counts jobs and edits, so acceptance is shown to submit and edit nothing. The guard's own branches
(races, every kind of local work, receipts in history) are covered by ``tests/test_publication*.py``;
here each refusal is shown once through the command.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.core.directed import reopen
from tests.directed_support import (
    Repo,
    World,
    blob,
    grant_for,
    make_project,
    rewrite_record,
    tree_after,
)
from tests.reference_platform.project import OTHER_REQUEST, REQUEST, TOOL, git
from tests.reference_platform.refplatform import PIPELINE

UNTINTED, TINTED = b'"strength": 0.0', b'"strength": 0.2'
THIRD_REQUEST = {"set": {"tint.strength": 0.4}}
FOURTH_REQUEST = {"set": {"tint.strength": 0.5}}
OUR_EDIT = "our unsaved edit\n"


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(*make_project(tmp_path))


def _main(root: Path) -> str:
    return git(root, "rev-parse", "refs/heads/main")


def _executed(
    world: World, request: dict[str, object], base: str, operation: str, fault: str = ""
) -> tuple[str, str]:
    """Run ``request`` on ``base`` under a grant for exactly the review; return the iteration and
    the attempt a person would select."""
    review = world.cli.review(request, base=base).json()
    done = world.cli.run(review, grant_for(review), operation, fault=fault)
    if fault == "die_after_ack":
        iteration = world.only_iteration()
        return iteration, f"{iteration}-attempt-001"
    ran = done.json()
    return str(ran["iteration_id"]), str(ran["attempts"][-1]["attempt_id"])


def _first_main(world: World) -> dict[str, object]:
    iteration, attempt = _executed(world, REQUEST, world.project.tip, "op-first")
    return world.cli.accept(iteration, attempt, world.project.tip, "first").json()


def _tinted(world: World, base: str) -> bytes:
    return blob(world.root, base, PIPELINE).replace(UNTINTED, TINTED)


def test_a_successful_result_becomes_main_only_when_accepted_and_keeps_unrelated_work(
    world: World,
) -> None:
    root = world.root
    (root / TOOL).parent.mkdir()
    (root / TOOL).write_text("#!/bin/sh\n")
    (root / TOOL).chmod(0o755)
    git(root, "add", TOOL)
    git(root, "commit", "--quiet", "-m", "Add an executable tool")
    start = _main(root)
    iteration, attempt = _executed(world, REQUEST, start, "op-first")
    assert _main(root) == start
    (root / "scratch.txt").write_text("untracked\n")
    (root / "NOTES.md").write_text(OUR_EDIT)
    jobs, edits = world.jobs(), len(world.scratch.edits())

    reply = world.cli.accept(iteration, attempt, start, "first").json()

    expected = tree_after(root, start, {PIPELINE: _tinted(world, start)})
    published = _main(root)
    assert reply == {
        "commit": published,
        "parent": start,
        "tree": expected,
        "iteration_id": iteration,
        "attempt_id": attempt,
    }
    assert git(root, "rev-list", "--parents", "-n1", published).split() == [published, start]
    assert git(root, "rev-parse", f"{published}^{{tree}}") == expected
    assert reopen(root, iteration).candidate_tree == expected
    assert git(root, "ls-tree", published, TOOL).startswith("100755 ")
    assert git(root, "symbolic-ref", "HEAD") == "refs/heads/main"
    assert (root / PIPELINE).read_bytes() == _tinted(world, start)
    assert (root / "NOTES.md").read_text() == OUR_EDIT
    assert sorted(git(root, "status", "--porcelain").splitlines()) == [
        " M NOTES.md",
        "?? scratch.txt",
    ]
    assert (world.jobs(), len(world.scratch.edits()), world.scratch.evaluations()) == (jobs, edits, [])
    shown = world.cli.show(iteration).json()
    assert {f["status"] for f in shown["attempts"][0]["files"]} == {"verified"}


def test_a_selected_result_on_an_established_main_advances_it_after_the_first(world: World) -> None:
    root = world.root
    first = _first_main(world)
    iteration, attempt = _executed(world, OTHER_REQUEST, str(first["commit"]), "op-next")
    jobs = world.jobs()

    refused_as_first = world.cli.accept(iteration, attempt, str(first["commit"]), "first").refusal()
    advanced = world.cli.accept(iteration, attempt, str(first["commit"])).json()

    assert refused_as_first["code"] == "ALREADY_ESTABLISHED"
    assert git(root, "rev-list", "--parents", "-n1", _main(root)).split() == [
        advanced["commit"],
        first["commit"],
    ]
    assert advanced["tree"] == reopen(root, iteration).candidate_tree
    assert world.jobs() == jobs


def test_the_receipt_survives_a_lost_reply_a_newer_revision_and_a_repeat(world: World) -> None:
    root = world.root
    first = _first_main(world)
    chosen, chosen_attempt = _executed(world, OTHER_REQUEST, str(first["commit"]), "op-chosen")
    original = world.cli.accept(chosen, chosen_attempt, str(first["commit"])).json()
    newer, newer_attempt = _executed(world, THIRD_REQUEST, str(original["commit"]), "op-newer")
    newest = world.cli.accept(newer, newer_attempt, str(original["commit"])).json()
    unaccepted, unaccepted_attempt = _executed(
        world, FOURTH_REQUEST, str(newest["commit"]), "op-unaccepted"
    )
    before, jobs = Repo.capture(root), world.jobs()

    reopened = world.cli.receipt(chosen, chosen_attempt).json()
    repeated = world.cli.accept(chosen, chosen_attempt, str(first["commit"])).json()
    changed = world.cli.accept(chosen, chosen_attempt, str(newest["commit"])).refusal()
    absent = world.cli.receipt(unaccepted, unaccepted_attempt).refusal()

    assert reopened == repeated == original
    assert original["parent"] == first["commit"]
    assert _main(root) == newest["commit"]
    assert changed["code"] == "IDENTITY_CONFLICT"
    assert absent["code"] == "RECEIPT_NOT_FOUND"
    assert Repo.capture(root) == before
    assert world.jobs() == jobs


def _forbidden(case: str, world: World, iteration: str, attempt: str) -> tuple[str, str, str, str]:
    """Prepare ``case`` and return what to ask for and the refusal code it must meet."""
    root, tip = world.root, world.project.tip
    if case == "advance_before_first":
        return iteration, attempt, tip, "NOT_ESTABLISHED"
    if case == "other_expected_main":
        return iteration, attempt, world.project.base, "STALE_BASE"
    if case == "main_moved":
        git(root, "commit", "--quiet", "--allow-empty", "-m", "Someone else moved Main")
        return iteration, attempt, tip, "STALE_BASE"
    if case == "other_attempt":
        return iteration, f"{iteration}-attempt-002", tip, "ATTEMPT_NOT_FOUND"
    if case == "local_edit":
        (root / PIPELINE).write_text(OUR_EDIT)
        return iteration, attempt, tip, "CHECKOUT_CONFLICT"
    return iteration, attempt, tip, "NOT_SUCCEEDED"


@pytest.mark.parametrize(
    "case",
    [
        "advance_before_first",
        "other_expected_main",
        "main_moved",
        "other_attempt",
        "local_edit",
        "failed",
        "uncertain",
    ],
)
def test_a_refused_acceptance_moves_nothing_and_keeps_the_work_and_evidence(
    world: World, case: str
) -> None:
    root = world.root
    fault = {"failed": "fail_with_partial", "uncertain": "die_after_ack"}.get(case, "")
    iteration, attempt = _executed(world, REQUEST, world.project.tip, "op-1", fault)
    acceptance = "advance" if case == "advance_before_first" else "first"
    wanted_iteration, wanted_attempt, expected_main, code = _forbidden(
        case, world, iteration, attempt
    )
    before, jobs, retained = Repo.capture(root), world.jobs(), reopen(root, iteration)

    refused = world.cli.accept(
        wanted_iteration, wanted_attempt, expected_main, acceptance
    ).refusal()

    assert refused["code"] == code
    assert Repo.capture(root) == before
    assert world.jobs() == jobs
    assert reopen(root, iteration) == retained
    if case == "local_edit":
        assert (root / PIPELINE).read_text() == OUR_EDIT


@pytest.mark.parametrize("claimed", ["contradicts", "other_mode"])
def test_a_candidate_that_is_not_the_one_authorized_cannot_be_accepted(
    world: World, claimed: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, tip = world.root, world.project.tip
    iteration, attempt = _executed(world, REQUEST, tip, "op-1")
    candidate = reopen(root, iteration).candidate_tree
    if claimed == "contradicts":
        tree = git(root, "rev-parse", f"{tip}^{{tree}}")
    else:
        monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "mode-index"))
        git(root, "read-tree", candidate)
        tinted = git(root, "rev-parse", f":{PIPELINE}")
        git(root, "update-index", "--cacheinfo", f"100755,{tinted},{PIPELINE}")
        tree = git(root, "write-tree")
        monkeypatch.delenv("GIT_INDEX_FILE")
    assert tree != candidate
    rewrite_record(root, iteration, candidate_tree=tree)
    before = Repo.capture(root)

    refused = world.cli.accept(iteration, attempt, tip, "first").refusal()

    assert refused["code"] == "CANDIDATE_TREE_MISMATCH"
    assert Repo.capture(root) == before
    assert _main(root) == tip


def test_a_checkout_that_cannot_follow_main_reports_the_published_commit_and_the_obstruction(
    world: World,
) -> None:
    root, tip = world.root, world.project.tip
    iteration, attempt = _executed(world, REQUEST, tip, "op-1")
    jobs = world.jobs()
    (root / "workflow").chmod(0o555)
    try:
        refused = world.cli.accept(iteration, attempt, tip, "first").refusal()
    finally:
        (root / "workflow").chmod(0o755)

    published = _main(root)
    assert refused["code"] == "CHECKOUT_OBSTRUCTED"
    assert published != tip
    assert git(root, "rev-list", "--parents", "-n1", published).split() == [published, tip]
    assert published in str(refused["message"])
    assert PIPELINE in str(refused["message"])
    assert world.cli.receipt(iteration, attempt).json()["commit"] == published
    assert world.jobs() == jobs
