"""A structural edit needs an explicit review mode and a grant that covers it (#226, R1 to R3).

The installed ``clo`` in a new process per command, a real Git project and the reference platform,
which counts what it really submitted. Its structural files are the input bindings and their
declarations. Ordinary review, grant and run keep the scope they had. The spelling of ``--structural``
and ``scope.structural_paths`` is provisional (see ``tests/directed_support.py``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.directed_support import Repo, World, grant_for, make_project, sha256
from tests.reference_platform.project import REQUEST, git
from tests.reference_platform.refplatform import BINDINGS, DECLARATIONS, PIPELINE

STRUCT = {"bind": {"source": "inputs/alt.txt", "mask": "inputs/mask.txt"}}
ALT, MASK = b"alternate source\n", b"mask source\n"
STRUCTURAL = sorted([BINDINGS, DECLARATIONS])
TWO = 2


@pytest.fixture
def world(tmp_path: Path) -> World:
    made = World(*make_project(tmp_path))
    (made.root / "inputs" / "alt.txt").write_bytes(ALT)
    (made.root / "inputs" / "mask.txt").write_bytes(MASK)
    return made


def _structural(world: World, *, fault: str = "") -> tuple[dict, dict]:
    review = world.cli.review(STRUCT, structural=True, fault=fault).json()
    return review, grant_for(review)


class TestReview:
    def test_shows_the_extra_paths_beside_the_editable_ones_and_the_actual_change(
        self, world: World
    ) -> None:
        before = Repo.capture(world.root)

        review = world.cli.review(STRUCT, structural=True).json()

        assert review["scope"]["allowed_paths"] == [PIPELINE]
        assert sorted(review["scope"]["structural_paths"]) == STRUCTURAL
        changed = {f["path"]: f["change"] for f in review["difference"]["files"]}
        assert changed == {BINDINGS: "modified", DECLARATIONS: "added"}
        assert review["targets"] == ["inputs.mask", "inputs.source"]
        assert {i["slot"]: i["sha256"] for i in review["inputs"]} == {
            "mask": sha256(MASK),
            "source": sha256(ALT),
        }
        assert review["blockers"] == []
        assert world.jobs() == 0
        assert before.undisturbed_by(Repo.capture(world.root))

    def test_lists_the_same_paths_in_text(self, world: World) -> None:
        world.cli.review(STRUCT, structural=True)
        request = world.scratch.root / "request.json"

        done = world.cli(
            "direct", "review", "--base", world.project.base, "--request", str(request),
            "--structural",
        )  # fmt: skip

        assert done.code == 0, done.stderr
        assert BINDINGS in done.stdout and DECLARATIONS in done.stdout

    def test_declares_the_paths_whatever_the_request_changes(self, world: World) -> None:
        review = world.cli.review(REQUEST, structural=True).json()

        assert sorted(review["scope"]["structural_paths"]) == STRUCTURAL
        assert [f["path"] for f in review["difference"]["files"]] == [PIPELINE]

    def test_leaves_the_ordinary_and_unchanged_reviews_without_structural_paths(
        self, world: World
    ) -> None:
        ordinary = world.cli.review(STRUCT).json()
        unchanged = world.cli.review_unchanged().json()

        assert ordinary["scope"]["allowed_paths"] == [PIPELINE]
        assert ordinary["scope"].get("structural_paths", []) == []
        blocked = " ".join(b["message"] for b in ordinary["blockers"])
        assert BINDINGS in blocked and DECLARATIONS in blocked
        assert unchanged["scope"].get("structural_paths", []) == []

    def test_is_refused_by_a_platform_that_declares_no_structural_paths(
        self, world: World
    ) -> None:
        path = world.root / "clo" / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["platform"] = "refplatform:PlainReferenceAdapter"
        path.write_text(json.dumps(manifest, indent=2) + "\n")
        git(world.root, "commit", "--quiet", "-am", "use a platform without structural paths")
        head = git(world.root, "rev-parse", "HEAD")

        assert world.cli.review(REQUEST, base=head).json()["scope"]["allowed_paths"] == [PIPELINE]
        world.cli.review(REQUEST, base=head, structural=True).refusal()
        assert world.jobs() == 0

    def test_reports_a_malformed_declaration_as_a_platform_failure(self, world: World) -> None:
        done = world.cli.review(STRUCT, structural=True, fault="malformed_structural_paths")

        error = done.refusal()
        assert "Traceback" not in done.stderr
        assert error["code"] == "PLATFORM_FAILED"
        assert "structural path declaration" in str(error["message"])
        assert world.jobs() == 0

    def test_shows_an_unresolved_input_and_cannot_be_run(self, world: World) -> None:
        review = world.cli.review(
            {"bind": {"source": "inputs/absent.txt"}}, structural=True
        ).json()

        assert any("absent.txt" in b["message"] for b in review["blockers"])
        world.cli.run(review, grant_for(review), "op-unresolved").refusal()
        assert world.jobs() == 0


class TestRun:
    def test_submits_once_under_a_structural_review_and_a_sufficient_grant(
        self, world: World
    ) -> None:
        review, grant = _structural(world)

        ran = world.cli.run(review, grant, "op-structural").json()

        assert ran["outcome"] == "succeeded"
        assert {f["path"] for f in ran["actual"]["files"]} == set(STRUCTURAL)
        [job] = world.scratch.submissions()
        assert job["source_sha256"] == sha256(ALT)
        assert world.cli.run(review, grant, "op-structural").json()["outcome"] == "succeeded"
        assert world.jobs() == 1

    def test_retries_a_known_failure_under_the_same_review_and_grant(self, world: World) -> None:
        review, grant = _structural(world)
        failed = world.cli.run(review, grant, "op-structural", fault="fail_with_partial").json()
        assert failed["outcome"] == "failed"
        [first] = failed["attempts"]

        retried = world.cli.retry(failed["iteration_id"], first["attempt_id"], review, grant).json()

        assert [a["outcome"] for a in retried["attempts"]] == ["failed", "succeeded"]
        assert [job["source_sha256"] for job in world.scratch.submissions()] == [sha256(ALT)] * TWO

    def test_keeps_an_ordinary_change_on_the_ordinary_scope(self, world: World) -> None:
        review = world.cli.review(REQUEST).json()
        grant = grant_for(review)

        ran = world.cli.run(review, grant, "op-ordinary").json()

        assert grant["allowed_paths"] == [PIPELINE]
        assert ran["outcome"] == "succeeded"
        assert world.jobs() == 1


def _omit_a_changed_file(_world: World, _review: dict, grant: dict) -> None:
    grant["allowed_paths"].remove(DECLARATIONS)


def _omit_an_affected_target(_world: World, _review: dict, grant: dict) -> None:
    grant["targets"].remove("inputs.mask")


def _grant_an_unpermitted_path(_world: World, _review: dict, grant: dict) -> None:
    grant["allowed_paths"].append("clo/policy.yaml")


def _forge_an_ordinary_review_into_a_structural_one(
    world: World, review: dict, grant: dict
) -> None:
    forged = world.cli.review(STRUCT).json()
    forged["blockers"] = []
    forged["scope"]["allowed_paths"] += STRUCTURAL
    review.clear()
    review.update(forged)
    grant.update(grant_for(forged))


def _forge_a_structural_path(_world: World, review: dict, grant: dict) -> None:
    review["scope"]["structural_paths"].append("clo/policy.yaml")
    grant["allowed_paths"].append("clo/policy.yaml")


def _present_the_ordinary_review(world: World, review: dict, _grant: dict) -> None:
    review.clear()
    review.update(world.cli.review(STRUCT).json())


def _nothing(*_: object) -> None:
    return None


Mutation = Callable[..., None]


class TestRefuses:
    @pytest.mark.parametrize(
        ("mutate", "fault"),
        [
            pytest.param(_omit_a_changed_file, "", id="grant_omits_a_changed_file"),
            pytest.param(_omit_an_affected_target, "", id="grant_omits_an_affected_target"),
            pytest.param(_grant_an_unpermitted_path, "", id="grant_exceeds_the_permitted_paths"),
            pytest.param(
                _forge_an_ordinary_review_into_a_structural_one, "", id="forged_ordinary_review"
            ),
            pytest.param(_forge_a_structural_path, "", id="forged_structural_path"),
            pytest.param(_present_the_ordinary_review, "", id="ordinary_review_of_the_change"),
            pytest.param(_nothing, "edit_manifest", id="edit_outside_the_supported_set"),
        ],
    )
    def test_with_zero_submissions(self, world: World, mutate: Mutation, fault: str) -> None:
        review, grant = _structural(world, fault=fault)
        mutate(world, review, grant)
        before = Repo.capture(world.root)

        done = world.cli.run(review, grant, "op-refused", fault=fault)

        done.refusal()
        assert world.jobs() == 0
        assert before.undisturbed_by(Repo.capture(world.root))

    def test_an_ordinary_review_with_a_grant_made_for_a_structural_one(self, world: World) -> None:
        wide = grant_for(world.cli.review(REQUEST, structural=True).json())
        ordinary = world.cli.review(REQUEST).json()
        assert wide["allowed_paths"] != grant_for(ordinary)["allowed_paths"]

        world.cli.run(ordinary, wide, "op-leak").refusal()

        assert world.jobs() == 0
