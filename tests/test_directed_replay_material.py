"""A reviewed candidate is rebuilt from the review's own patch, so altered replay material must not run.

The patch and the tree id travel in the review document, which a client holds and can change. The
grant holds the digest of the candidate that was authorized, so any change to the patch, the tree,
the request or the base must fail before a submission and leave the operator's files alone.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from tests.directed_support import Repo, World, grant_for, make_project
from tests.reference_platform.project import REQUEST

ESCAPE = "escaped.txt"
NOT_A_TREE = "0" * 40


def _strength(review: dict) -> None:
    review["difference"]["diff"] = review["difference"]["diff"].replace("0.2", "0.9")


def _extra_file(review: dict) -> None:
    review["difference"]["diff"] += (
        "diff --git a/NOTES.md b/NOTES.md\nnew file mode 100644\n"
        "--- /dev/null\n+++ b/NOTES.md\n@@ -0,0 +1 @@\n+not reviewed\n"
    )


def _outside_the_checkout(review: dict) -> None:
    review["difference"]["diff"] += (
        f"diff --git a/../{ESCAPE} b/../{ESCAPE}\nnew file mode 100644\n"
        f"--- /dev/null\n+++ b/../{ESCAPE}\n@@ -0,0 +1 @@\n+outside\n"
    )


def _under_git(review: dict) -> None:
    review["difference"]["diff"] += (
        "diff --git a/.git/hooks/post-checkout b/.git/hooks/post-checkout\nnew file mode 100755\n"
        "--- /dev/null\n+++ b/.git/hooks/post-checkout\n@@ -0,0 +1 @@\n+touch hooked\n"
    )


def _other_tree(review: dict) -> None:
    review["candidate_tree"] = NOT_A_TREE


def _emptied(review: dict) -> None:
    review["difference"]["diff"] = ""


def _lone_surrogate(review: dict) -> None:
    review["difference"]["diff"] += "\udce9"


@pytest.mark.parametrize(
    "alter",
    [
        _strength,
        _extra_file,
        _outside_the_checkout,
        _under_git,
        _other_tree,
        _emptied,
        _lone_surrogate,
    ],
)
def test_altered_replay_material_submits_nothing_and_writes_no_operator_file(
    tmp_path: Path, alter: Callable[[dict], None]
) -> None:
    world = World(*make_project(tmp_path))
    review = world.cli.review(REQUEST).json()
    grant = grant_for(review)
    alter(review)
    before = Repo.capture(world.root)

    world.cli.run(review, grant, "op-altered").refusal()

    assert world.jobs() == 0
    assert len(world.scratch.edits()) == 1
    assert before.undisturbed_by(Repo.capture(world.root))
    assert not (world.root.parent / ESCAPE).exists()
    assert not list(tmp_path.rglob(ESCAPE))
    assert not list(world.root.rglob("hooked"))
