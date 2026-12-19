"""The exact tree a directed iteration ran, kept and read back (#220, R1 to R4).

``Iteration.candidate_tree`` is the Git tree id of the prepared candidate: the true starting
commit's tree with only the reviewed edits applied. Expected trees are worked out with plain Git in
a throwaway clone (``tests.directed_support.tree_after``), never from Optimus, and the record is read
through the public reader ``clo.core.directed.reopen`` and with plain ``git``. Nothing here fixes
where Optimus keeps the tree, how a reviewed candidate is carried from review to run or what a
refusal is called; the client spelling stays that of ``tests/directed_support.py``.

The reference platform's editor counts every call (``edit`` ledger entries) and, under
``REFERENCE_EDITOR=drifts``, is not repeatable, so a run that asked it again would not run what was
reviewed. The ``selected`` version is a side commit that differs from the base by an extra surface
directory with a file to keep and one to remove, and by an executable outside the scope, while the
unrelated tip stays checked out.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from clo.core import git_ops
from clo.core.directed import DirectedError, reopen
from tests.directed_support import (
    Cli,
    Repo,
    World,
    blob,
    clone_project,
    grant_for,
    make_project,
    tree_after,
)
from tests.reference_platform.project import (
    INPUT_BYTES,
    KEEP,
    NEW,
    OLD,
    REQUEST,
    TOOL,
    git,
    select_richer_version,
)
from tests.reference_platform.refplatform import PIPELINE, render_bytes

UNTINTED, TINTED = b'"strength": 0.0', b'"strength": 0.2'
ADDED = "added by the reviewed edit\n"
FILE_REQUEST = {"set": {"tint.strength": 0.2}, "files": {NEW: ADDED, OLD: None}}
PREFIX = "refs/heads/clo/directed/"
NOT_AN_OBJECT = "0" * 39 + "1"
REVIEWED_TINT_STRENGTH = 0.2


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(*make_project(tmp_path))


@pytest.fixture
def selected(world: World) -> str:
    return select_richer_version(world.project)


def _tinted(world: World, base: str) -> bytes:
    return blob(world.root, base, PIPELINE).replace(UNTINTED, TINTED)


def _file_edits(world: World, base: str) -> dict[str, bytes | None]:
    return {PIPELINE: _tinted(world, base), NEW: ADDED.encode(), OLD: None}


def _tree_of(root: Path, rev: str) -> str:
    return git(root, "rev-parse", f"{rev}^{{tree}}")


def _listing(root: Path, tree: str) -> list[str]:
    return git(root, "ls-tree", "-r", tree).splitlines()


def _paths(root: Path, tree: str) -> list[str]:
    return git(root, "ls-tree", "-r", "--name-only", tree).splitlines()


def _records(root: Path, iteration: str) -> list[dict]:
    """Every retained step of the iteration, oldest first, as its commit holds it."""
    commits = git(root, "rev-list", "--reverse", PREFIX + iteration).splitlines()
    held = [c for c in commits if git(root, "ls-tree", "--name-only", c, "iteration.json")]
    return [json.loads(git(root, "show", f"{c}:iteration.json")) for c in held]


def _out(world: World, attempt: dict, root: Path | None = None) -> bytes:
    [out] = [f for f in attempt["files"] if f["path"].endswith("out.txt")]
    return ((root or world.root) / out["path"]).read_bytes()


class TestFixturesAreSound:
    """Setup that is green on its own, so a red result below names the behavior and not the setup."""

    def test_the_oracle_agrees_with_git_and_the_selected_version_is_not_the_tip(
        self, world: World, selected: str
    ) -> None:
        root = world.root
        assert tree_after(root, selected, {}) == _tree_of(root, selected)
        assert tree_after(root, world.project.base, {}) == _tree_of(root, world.project.base)
        assert git(root, "rev-parse", f"{selected}^") == world.project.base
        assert git(root, "rev-parse", "HEAD") == world.project.tip != selected
        assert git(root, "ls-tree", selected, TOOL).startswith("100755 ")

    def test_a_review_of_file_edits_shows_each_kind_and_asks_the_editor_once(
        self, world: World, selected: str
    ) -> None:
        review = world.cli.review(FILE_REQUEST, base=selected).json()

        kinds = {f["path"]: f["change"] for f in review["difference"]["files"]}
        assert kinds == {PIPELINE: "modified", NEW: "added", OLD: "deleted"}
        assert review["base"]["commit"] == selected
        assert review["blockers"] == []
        assert len(world.scratch.edits()) == 1
        assert world.jobs() == 0

    @pytest.mark.parametrize("fault", ["widen_scope", "resource_blocked"])
    def test_a_reviewed_candidate_with_blockers_is_not_run_when_the_platform_would_now_see_none(
        self, world: World, fault: str
    ) -> None:
        review = world.cli.review(REQUEST, fault=fault).json()
        assert review["blockers"]
        before = Repo.capture(world.root)

        world.cli.run(review, grant_for(review), "op-blocked").refusal()

        assert world.jobs() == 0
        assert git(world.root, "for-each-ref", PREFIX) == ""
        assert before.undisturbed_by(Repo.capture(world.root))


class TestTheTreeThatRan:
    def test_an_exact_edit_on_an_older_version_records_its_tree_before_the_platform_starts(
        self, world: World, selected: str
    ) -> None:
        root = world.root
        review = world.cli.review(FILE_REQUEST, base=selected).json()
        before = Repo.capture(root)

        ran = world.cli.run(review, grant_for(review), "op-tree").json()

        expected = tree_after(root, selected, _file_edits(world, selected))
        record = reopen(root, ran["iteration_id"])
        assert record.parent.commit == selected
        assert record.candidate_tree == expected
        assert git(root, "ls-tree", expected, TOOL).startswith("100755 ")
        assert _out(world, ran["attempts"][0]) == render_bytes(
            blob(root, expected, PIPELINE), INPUT_BYTES
        )
        claim, *_ = _records(root, ran["iteration_id"])
        assert (claim["outcome"], claim["candidate_tree"]) == ("uncertain", expected)
        assert len(world.scratch.edits()) == 1
        after = Repo.capture(root)
        assert before.undisturbed_by(after)
        branch = PREFIX + ran["iteration_id"]
        assert {r for r in after.refs if r.startswith("refs/heads/")} - set(before.refs) <= {branch}

    def test_a_deliberate_unchanged_run_records_the_selected_versions_own_tree(
        self, world: World, selected: str
    ) -> None:
        review = world.cli.review_unchanged(base=selected).json()

        ran = world.cli.run(review, grant_for(review), "op-same").json()

        record = reopen(world.root, ran["iteration_id"])
        assert record.candidate_tree == _tree_of(world.root, selected)
        assert (record.parent.commit, record.actual.files) == (selected, [])
        assert world.scratch.edits() == []
        assert world.jobs() == 1


class TestTheReviewedCandidateIsNotEditedAgain:
    def test_it_runs_as_reviewed_when_the_editor_would_not_repeat_itself(self, world: World) -> None:
        world.cli.env["REFERENCE_EDITOR"] = "drifts"
        review = world.cli.review(REQUEST).json()
        assert review["settings"]["tint.strength"] == REVIEWED_TINT_STRENGTH
        base = world.project.base

        ran = world.cli.run(review, grant_for(review), "op-once").json()

        reviewed = _tinted(world, base)
        assert ran["outcome"] == "succeeded"
        assert len(world.scratch.edits()) == 1
        assert ran["reviewed_settings"] == review["settings"]
        assert _out(world, ran["attempts"][0]) == render_bytes(reviewed, INPUT_BYTES)
        assert reopen(world.root, ran["iteration_id"]).candidate_tree == tree_after(
            world.root, base, {PIPELINE: reviewed}
        )

    def test_a_lost_reply_a_recovery_and_a_retry_keep_the_one_tree_and_never_edit_again(
        self, world: World
    ) -> None:
        world.cli.env["REFERENCE_EDITOR"] = "drifts"
        review = world.cli.review(REQUEST).json()
        grant = grant_for(review)
        expected = tree_after(world.root, world.project.base, {PIPELINE: _tinted(world, world.project.base)})
        died = world.cli.run(review, grant, "op-1", fault="die_after_ack")
        assert git(world.root, "for-each-ref", PREFIX), died.stderr
        iteration = world.only_iteration()
        assert reopen(world.root, iteration).candidate_tree == expected

        failed = world.cli.recover(iteration, fault="lookup_failed").json()
        [first] = failed["attempts"]
        retried = world.cli.retry(iteration, first["attempt_id"], review, grant).json()

        assert [a["outcome"] for a in retried["attempts"]] == ["failed", "succeeded"]
        assert reopen(world.root, iteration).candidate_tree == expected
        assert {r["candidate_tree"] for r in _records(world.root, iteration)} == {expected}
        assert len(world.scratch.edits()) == 1
        assert world.jobs() == 2  # noqa: PLR2004 -- the lost reply's job and the retry's
        assert _out(world, retried["attempts"][1]) == render_bytes(
            blob(world.root, expected, PIPELINE), INPUT_BYTES
        )


class TestReopenAfterTheCheckoutIsGone:
    def test_a_clone_verifies_the_tree_and_inspects_each_kind_of_file_without_local_media(
        self, world: World, selected: str, tmp_path: Path
    ) -> None:
        review = world.cli.review(FILE_REQUEST, base=selected).json()
        ran = world.cli.run(review, grant_for(review), "op-clone").json()
        world.scratch.discard_temporary_storage(world.root)
        (world.root / "NOTES.md").write_text("an unrelated edit in the working copy\n")
        clone = clone_project(world.project, tmp_path / "clone")
        root, iteration = clone.root, ran["iteration_id"]
        before = Repo.capture(root)

        record = reopen(root, iteration)
        shown = Cli(clone, world.scratch).show(iteration).json()

        expected = tree_after(world.root, selected, _file_edits(world, selected))
        assert record.candidate_tree == shown["candidate_tree"] == expected
        assert record.parent.commit == selected
        changes = git(root, "diff-tree", "-r", "--no-renames", "--name-status", selected, expected)
        assert dict(line.split("\t")[::-1] for line in changes.splitlines()) == {
            PIPELINE: "M",
            NEW: "A",
            OLD: "D",
        }
        was = _paths(root, selected)
        assert _paths(root, expected) == sorted([*(p for p in was if p != OLD), NEW])
        unchanged = [line for line in _listing(root, selected) if line.endswith((KEEP, TOOL))]
        assert unchanged and set(unchanged) <= set(_listing(root, expected))
        assert blob(root, expected, NEW) == ADDED.encode()
        assert {f["status"] for f in shown["attempts"][0]["files"]} == {"missing"}
        assert before.undisturbed_by(Repo.capture(root))
        assert world.jobs() == 1


def _rewrite_record(root: Path, iteration: str, **changes: object) -> None:
    branch = f"clo/directed/{iteration}"
    tip = git(root, "rev-parse", f"refs/heads/{branch}")
    document = json.loads(git(root, "show", f"{tip}:iteration.json"))
    document.update(changes)
    git_ops.commit_record(
        branch=branch,
        files={"iteration.json": (json.dumps(document, indent=2) + "\n").encode()},
        message="rewritten by the test",
        tip=tip,
        cwd=root,
    )


class TestACandidateThatCannotBeVerified:
    @pytest.mark.parametrize("claimed", ["absent", "contradicts", "other_mode"])
    def test_is_refused_by_the_reader_and_the_command_instead_of_read_as_verified(
        self, world: World, claimed: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = world.root
        review, grant = world.authorized(REQUEST)
        ran = world.cli.run(review, grant, "op-1").json()
        iteration = ran["iteration_id"]
        assert reopen(root, iteration).candidate_tree == tree_after(
            root, world.project.base, {PIPELINE: _tinted(world, world.project.base)}
        )
        if claimed == "absent":
            tree = NOT_AN_OBJECT
        elif claimed == "contradicts":
            tree = _tree_of(root, world.project.base)
        else:
            monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "mode-index"))
            git(root, "read-tree", reopen(root, iteration).candidate_tree)
            tinted = git(root, "rev-parse", f":{PIPELINE}")
            git(root, "update-index", "--cacheinfo", f"100755,{tinted},{PIPELINE}")
            tree = git(root, "write-tree")
            monkeypatch.delenv("GIT_INDEX_FILE")
        _rewrite_record(root, iteration, candidate_tree=tree)
        before = Repo.capture(root)

        with pytest.raises(DirectedError) as refused:
            reopen(root, iteration)

        assert refused.value.code not in ("ITERATION_NOT_FOUND", "RECORD_INVALID")
        shown = world.cli.show(iteration).refusal()
        assert shown["code"] == refused.value.code
        assert world.jobs() == 1
        assert before.undisturbed_by(Repo.capture(root))


class TestAChangeThatCannotBeReviewedAsUtf8:
    def test_removing_a_latin1_file_is_refused_before_anything_is_submitted(
        self, world: World, selected: str
    ) -> None:
        latin1 = b"caf\xe9 one\n"
        git(world.root, "read-tree", "--index-output=.git/latin1-index", selected)
        env = {"GIT_INDEX_FILE": str(world.root / ".git" / "latin1-index")}
        blob_id = subprocess.run(
            ["git", "-C", str(world.root), "hash-object", "-w", "--stdin"],
            input=latin1, capture_output=True, check=True,
        ).stdout.decode().strip()  # fmt: skip
        subprocess.run(
            ["git", "-C", str(world.root), "update-index", "--cacheinfo", f"100644,{blob_id},{OLD}"],
            env={**os.environ, **env}, check=True,
        )  # fmt: skip
        tree = subprocess.run(
            ["git", "-C", str(world.root), "write-tree"],
            env={**os.environ, **env}, capture_output=True, check=True,
        ).stdout.decode().strip()  # fmt: skip
        older = git(world.root, "commit-tree", tree, "-p", selected, "-m", "latin-1 old file")
        before = Repo.capture(world.root)

        refused = world.cli.review(FILE_REQUEST, base=older).refusal()

        assert refused["code"] == "PATCH_NOT_UTF8"
        assert "Traceback" not in refused["message"]
        assert "caf" not in refused["message"]
        assert world.jobs() == 0
        assert git(world.root, "for-each-ref", PREFIX) == ""
        assert before.undisturbed_by(Repo.capture(world.root))
