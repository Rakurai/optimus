"""Publication of a selected execution's retained tree onto ``refs/heads/main`` of a real project.

The interface is ``clo.core.publication``::

    preflight(project, *, base, tree, acceptance) -> None
    publish(project, *, iteration_id, attempt_id, expected_main, acceptance) -> Receipt
    receipt(project, *, iteration_id, attempt_id) -> Receipt | None

``acceptance`` is ``"first"`` for the first accepted result of a project, whose Main may already
hold a marker commit, and ``"advance"`` for an established Main. The expected base is the
retained iteration's parent and must be the actual Main (``expected_main``). Refusals are
:class:`PublicationError` with a ``code``; a ref that moved while the checkout could not follow raises :class:`CheckoutObstructed`, which carries the
``receipt`` and the ``paths`` still out of step. A :class:`Receipt` has ``commit``, ``parent``,
``tree``, ``iteration_id`` and ``attempt_id``. A publication already recorded in Main's history
for an identity is consulted first: the same approval returns its receipt, another expected Main
or acceptance mode is an ``IDENTITY_CONFLICT``.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from clo.core.directed import DirectedError, load_iteration, reopen
from clo.core.publication import (
    CheckoutObstructed,
    PublicationError,
    preflight,
    publish,
    receipt,
)
from tests.directed_support import rewrite_record
from tests.publication_support import Execution, Project, git, make_project, retain_execution


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return make_project(tmp_path / "project")


def accept(project: Project, execution: Execution, acceptance: str = "advance") -> str:
    return publish(
        project.root,
        iteration_id=execution.iteration_id,
        attempt_id=execution.attempt_id,
        expected_main=execution.base,
        acceptance=acceptance,
    ).commit


def refusal(project: Project, execution: Execution, acceptance: str = "advance") -> str:
    with pytest.raises(PublicationError) as refused:
        accept(project, execution, acceptance)
    return refused.value.code


def first_main(project: Project) -> str:
    execution = retain_execution(
        project, "first", base=project.marker, changes={"app.txt": "app v1\n", "new.txt": "n\n"}
    )
    return accept(project, execution, "first")


def test_a_retained_fixture_execution_is_one_the_producers_reader_verifies(
    project: Project,
) -> None:
    execution = retain_execution(project, "sound", base=project.marker, changes={"app.txt": "x\n"})

    assert reopen(project.root, execution.iteration_id).candidate_tree == execution.tree


def test_first_acceptance_writes_the_exact_tree_as_one_child_of_the_actual_tip(
    project: Project,
) -> None:
    execution = retain_execution(
        project, "first", base=project.marker, changes={"app.txt": "app v1\n", "new.txt": "n\n"}
    )

    published = publish(
        project.root,
        iteration_id=execution.iteration_id,
        attempt_id=execution.attempt_id,
        expected_main=execution.base,
        acceptance="first",
    )

    assert project.main() == published.commit
    assert project.parents(published.commit) == [project.marker]
    assert project.tree_of(published.commit) == execution.tree
    assert (published.parent, published.tree) == (project.marker, execution.tree)
    assert (published.iteration_id, published.attempt_id) == (
        execution.iteration_id,
        execution.attempt_id,
    )
    assert git(project.root, "merge-base", "--is-ancestor", project.marker, published.commit) == ""
    assert (project.file("app.txt"), project.file("new.txt")) == ("app v1\n", "n\n")
    assert project.status() == ""


def test_a_fresh_execution_may_advance_unchanged_content(project: Project) -> None:
    advanced = first_main(project)
    again = retain_execution(project, "again", base=advanced, changes={})

    repeated = accept(project, again)

    assert project.parents(repeated) == [advanced]
    assert project.tree_of(repeated) == project.tree_of(advanced)
    assert repeated != advanced


def test_acceptance_must_match_whether_main_is_established(project: Project) -> None:
    unaccepted = retain_execution(project, "early", base=project.marker, changes={"app.txt": "x\n"})
    assert refusal(project, unaccepted, "advance") == "NOT_ESTABLISHED"
    assert project.main() == project.marker

    advanced = first_main(project)
    stale_first = retain_execution(project, "late", base=advanced, changes={"app.txt": "y\n"})
    assert refusal(project, stale_first, "first") == "ALREADY_ESTABLISHED"
    assert project.main() == advanced


@pytest.mark.parametrize("outcome", ["failed", "uncertain", "not_submitted"])
def test_only_a_succeeded_attempt_authorizes_publication(project: Project, outcome: str) -> None:
    first_main(project)
    tip = project.main()
    ended = retain_execution(
        project, outcome, base=tip, changes={"app.txt": "z\n"}, outcome=outcome
    )

    assert refusal(project, ended) == "NOT_SUCCEEDED"
    assert project.main() == tip


def test_an_execution_nobody_retained_authorizes_nothing(project: Project) -> None:
    first_main(project)
    tip = project.main()
    real = retain_execution(project, "real", base=tip, changes={"app.txt": "z\n"})

    unknown = Execution("iter-0123456789abcdef", real.attempt_id, real.tree, tip)
    assert refusal(project, unknown) == "ITERATION_NOT_FOUND"
    other_attempt = Execution(real.iteration_id, real.iteration_id + "-attempt-002", real.tree, tip)
    assert refusal(project, other_attempt) == "ATTEMPT_NOT_FOUND"
    assert project.main() == tip


def test_a_record_whose_tree_contradicts_its_grant_publishes_nothing(project: Project) -> None:
    tip = first_main(project)
    retained = retain_execution(project, "reviewed", base=tip, changes={"app.txt": "reviewed\n"})
    wider = retain_execution(project, "wider", base=tip, changes={"extra.txt": "sneaked\n"})
    rewrite_record(project.root, retained.iteration_id, candidate_tree=wider.tree)

    with pytest.raises(DirectedError) as refused:
        accept(project, retained)

    assert refused.value.code == "CANDIDATE_TREE_MISMATCH"
    assert project.main() == tip


def test_two_executions_of_one_tip_advance_main_once(project: Project) -> None:
    tip = first_main(project)
    winner = retain_execution(project, "winner", base=tip, changes={"app.txt": "winner\n"})
    loser = retain_execution(project, "loser", base=tip, changes={"app.txt": "loser\n"})
    renewed = retain_execution(project, "renewed", base=tip, changes={"keep.txt": "again\n"})

    won = accept(project, winner)

    assert refusal(project, loser) == "STALE_BASE"
    assert project.main() == won
    assert project.parents(won) == [tip]
    assert load_iteration(project.root, loser.iteration_id) is not None
    assert git(project.root, "cat-file", "-t", loser.tree) == "tree"
    assert refusal(project, renewed) == "STALE_BASE"
    followed = retain_execution(project, "followed", base=won, changes={"keep.txt": "again\n"})
    assert project.parents(accept(project, followed)) == [won]


def test_simultaneous_acceptances_of_one_tip_publish_exactly_one(project: Project) -> None:
    tip = first_main(project)
    contenders = [
        retain_execution(project, f"race-{n}", base=tip, changes={"app.txt": f"race {n}\n"})
        for n in range(2)
    ]
    outcomes: list[str] = []
    start = threading.Barrier(len(contenders))

    def attempt(execution: Execution) -> None:
        start.wait()
        try:
            outcomes.append(accept(project, execution))
        except PublicationError as refused:
            outcomes.append(refused.code)

    threads = [threading.Thread(target=attempt, args=(e,)) for e in contenders]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    [advance] = [o for o in outcomes if o != "STALE_BASE"]
    assert sorted(outcomes) == sorted([advance, "STALE_BASE"])
    assert project.main() == advance
    assert project.parents(advance) == [tip]
    assert git(project.root, "rev-list", "--count", f"{tip}..main") == "1"


def test_a_stale_start_is_refused_before_anything_could_be_submitted(project: Project) -> None:
    tip = first_main(project)
    reviewed = retain_execution(project, "reviewed", base=tip, changes={"app.txt": "r\n"})
    preflight(project.root, base=tip, tree=reviewed.tree, acceptance="advance")

    accept(project, retain_execution(project, "other", base=tip, changes={"keep.txt": "o\n"}))

    with pytest.raises(PublicationError) as stale:
        preflight(project.root, base=tip, tree=reviewed.tree, acceptance="advance")
    assert stale.value.code == "STALE_BASE"


def local_edit(project: Project, kind: str) -> tuple[dict[str, str | None], str]:
    """Prepare local work a candidate must not overwrite and return the candidate's change and the
    path that is in the way."""
    root = project.root
    if kind == "unstaged":
        (root / "app.txt").write_text("my unsaved edit\n")
        return {"app.txt": "app v2\n"}, "app.txt"
    if kind == "staged":
        (root / "app.txt").write_text("my staged edit\n")
        git(root, "add", "app.txt")
        return {"app.txt": "app v2\n"}, "app.txt"
    if kind == "untracked":
        (root / "mine.txt").write_text("my file\n")
        return {"mine.txt": "theirs\n"}, "mine.txt"
    (root / "build.log").write_text("my ignored file\n")
    return {"build.log": "theirs\n"}, "build.log"


@pytest.mark.parametrize("kind", ["unstaged", "staged", "untracked", "ignored"])
def test_local_work_a_result_would_overwrite_blocks_publication_before_anything_moves(
    project: Project, kind: str
) -> None:
    tip = first_main(project)
    changes, path = local_edit(project, kind)
    execution = retain_execution(project, "wants-overwrite", base=tip, changes=changes)
    before = (project.refs(), project.status(), (project.root / path).read_text())

    with pytest.raises(PublicationError) as at_start:
        preflight(project.root, base=tip, tree=execution.tree, acceptance="advance")
    assert at_start.value.code == "CHECKOUT_CONFLICT"
    assert path in at_start.value.message
    assert refusal(project, execution) == "CHECKOUT_CONFLICT"

    assert (project.refs(), project.status(), (project.root / path).read_text()) == before


def test_unrelated_local_work_survives_an_advance(project: Project) -> None:
    tip = first_main(project)
    (project.root / "keep.txt").write_text("my edit of an unrelated file\n")
    (project.root / "staged.txt").write_text("staged and new\n")
    git(project.root, "add", "staged.txt")
    (project.root / "scratch.txt").write_text("untracked\n")
    (project.root / "debug.log").write_text("ignored\n")
    before = project.status()
    execution = retain_execution(project, "advance", base=tip, changes={"app.txt": "app v2\n"})

    published = accept(project, execution)

    assert project.main() == published
    assert git(project.root, "symbolic-ref", "HEAD") == "refs/heads/main"
    assert project.file("app.txt") == "app v2\n"
    assert project.file("keep.txt") == "my edit of an unrelated file\n"
    assert project.file("scratch.txt") == "untracked\n"
    assert project.file("debug.log") == "ignored\n"
    assert project.status() == before
    assert git(project.root, "show", ":staged.txt") == "staged and new"


def test_a_checkout_that_cannot_follow_the_ref_reports_the_published_commit(
    project: Project,
) -> None:
    first_main(project)
    (project.root / "docs").mkdir()
    (project.root / "docs" / "note.txt").write_text("note\n")
    git(project.root, "add", "docs/note.txt")
    git(project.root, "commit", "-q", "-m", "Add docs")
    tip = project.main()
    (project.root / "keep.txt").write_text("my edit\n")
    execution = retain_execution(
        project,
        "obstructed",
        base=tip,
        changes={"docs/added.txt": "added\n", "app.txt": "app v2\n"},
    )
    (project.root / "docs").chmod(0o555)
    try:
        with pytest.raises(CheckoutObstructed) as obstructed:
            accept(project, execution)
    finally:
        (project.root / "docs").chmod(0o755)

    published = obstructed.value.receipt
    assert project.main() == published.commit
    assert project.parents(published.commit) == [tip]
    assert "docs/added.txt" in obstructed.value.paths
    assert not (project.root / "docs" / "added.txt").exists()
    assert project.file("keep.txt") == "my edit\n"
    assert receipt(
        project.root, iteration_id=execution.iteration_id, attempt_id=execution.attempt_id
    ) == published


def test_the_original_request_recovers_its_receipt_after_main_moved_on(project: Project) -> None:
    tip = first_main(project)
    chosen = retain_execution(project, "chosen", base=tip, changes={"app.txt": "chosen\n"})
    original = publish(
        project.root,
        iteration_id=chosen.iteration_id,
        attempt_id=chosen.attempt_id,
        expected_main=chosen.base,
        acceptance="advance",
    )
    later = accept(
        project, retain_execution(project, "later", base=original.commit, changes={"keep.txt": "l\n"})
    )
    refs_before = project.refs()

    replayed = publish(
        project.root,
        iteration_id=chosen.iteration_id,
        attempt_id=chosen.attempt_id,
        expected_main=chosen.base,
        acceptance="advance",
    )

    assert replayed == original
    assert project.refs() == refs_before
    assert project.main() == later


def test_a_fresh_process_recovers_the_same_receipt_and_an_unpublished_one_is_absent(
    project: Project,
) -> None:
    tip = first_main(project)
    chosen = retain_execution(project, "chosen", base=tip, changes={"app.txt": "chosen\n"})
    unpublished = retain_execution(project, "unpublished", base=tip, changes={"keep.txt": "u\n"})
    original = publish(
        project.root,
        iteration_id=chosen.iteration_id,
        attempt_id=chosen.attempt_id,
        expected_main=chosen.base,
        acceptance="advance",
    )
    accept(
        project, retain_execution(project, "later", base=original.commit, changes={"keep.txt": "l\n"})
    )

    def reopen(execution: Execution) -> object:
        script = (
            "import sys, json, pathlib\n"
            "from clo.core.publication import receipt\n"
            "found = receipt(pathlib.Path(sys.argv[1]), iteration_id=sys.argv[2],"
            " attempt_id=sys.argv[3])\n"
            "print(json.dumps(None if found is None else found.model_dump(mode='json')))\n"
        )
        done = subprocess.run(
            [sys.executable, "-I", "-c", script, str(project.root), execution.iteration_id,
             execution.attempt_id],
            capture_output=True,
            text=True,
            check=True,
        )  # fmt: skip
        return json.loads(done.stdout)

    assert reopen(chosen) == original.model_dump(mode="json")
    assert reopen(unpublished) is None


def test_an_identity_cannot_publish_twice_on_other_approval_content(project: Project) -> None:
    tip = first_main(project)
    chosen = retain_execution(project, "chosen", base=tip, changes={"app.txt": "chosen\n"})
    published = accept(project, chosen)
    refs_before = project.refs()

    other_main = Execution(chosen.iteration_id, chosen.attempt_id, chosen.tree, project.marker)

    assert refusal(project, other_main) == "IDENTITY_CONFLICT"
    assert accept(project, chosen) == published
    assert project.refs() == refs_before


def test_a_replay_with_the_other_acceptance_mode_is_not_the_original_approval(
    project: Project,
) -> None:
    first = retain_execution(
        project, "first", base=project.marker, changes={"app.txt": "app v1\n"}
    )
    published = accept(project, first, "first")
    advanced = retain_execution(project, "next", base=published, changes={"keep.txt": "k\n"})
    second = accept(project, advanced)
    refs_before = project.refs()

    assert refusal(project, first, "advance") == "IDENTITY_CONFLICT"
    assert refusal(project, advanced, "first") == "IDENTITY_CONFLICT"
    assert accept(project, first, "first") == published
    assert accept(project, advanced) == second
    assert project.refs() == refs_before
