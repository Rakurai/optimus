"""Retry of a known failure and deliberate repeat of an unchanged version (#197, R3, R4 and R5).

Separate ``clo`` processes, a real Git project and the reference platform, which counts what it
really submitted. ``direct retry`` and ``direct review --unchanged`` are provisional spelling.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from tests.directed_support import Repo, World, blob, grant_for, make_project
from tests.reference_platform.project import INPUT_BYTES, OTHER_REQUEST, REQUEST, git
from tests.reference_platform.refplatform import PIPELINE, render_bytes


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(*make_project(tmp_path))


TWO = 2


def _failed(world: World) -> tuple[dict, dict, dict]:
    review, grant = world.authorized(REQUEST)
    ran = world.cli.run(review, grant, "op-1", fault="fail_with_partial").json()
    assert ran["outcome"] == "failed"
    return review, grant, ran


def _out(world: World, attempt: dict) -> Path:
    [out] = [f for f in attempt["files"] if f["path"].endswith("out.txt")]
    return world.root / out["path"]


class TestRetryAKnownFailure:
    def test_adds_a_distinct_attempt_under_the_same_iteration_and_keeps_the_first(
        self, world: World
    ) -> None:
        review, grant, failed = _failed(world)
        [first] = failed["attempts"]
        partial = _out(world, first).read_bytes()
        assert partial.startswith(b"partial")

        retried = world.cli.retry(failed["iteration_id"], first["attempt_id"], review, grant).json()

        assert (retried["iteration_id"], retried["operation_id"]) == (
            failed["iteration_id"],
            "op-1",
        )
        [kept, second] = retried["attempts"]
        assert kept == first
        assert second["attempt_id"] != first["attempt_id"]
        assert retried["outcome"] == second["outcome"] == "succeeded"
        assert [s["token"] for s in world.scratch.submissions()] == [
            first["attempt_id"],
            second["attempt_id"],
        ]
        assert first["submissions"][0]["reference"] != second["submissions"][0]["reference"]
        assert _out(world, first).read_bytes() == partial
        tinted = blob(world.root, world.project.base, PIPELINE).replace(
            b'"strength": 0.0', b'"strength": 0.2'
        )
        assert _out(world, second).read_bytes() == render_bytes(tinted, INPUT_BYTES)
        assert _out(world, second) != _out(world, first)
        assert world.cli.show(failed["iteration_id"]).json() == retried

        world.cli.retry(failed["iteration_id"], first["attempt_id"], review, grant)

        assert world.jobs() == TWO
        assert len(world.cli.show(failed["iteration_id"]).json()["attempts"]) == TWO

    def test_is_claimed_before_dispatch_and_an_uncertain_retry_cannot_be_retried_again(
        self, world: World
    ) -> None:
        review, grant, failed = _failed(world)
        [first] = failed["attempts"]
        iteration = failed["iteration_id"]

        died = world.cli.retry(iteration, first["attempt_id"], review, grant, fault="die_after_submit")

        assert died.code != 0
        [kept, second] = world.cli.show(iteration).json()["attempts"]
        assert kept == first
        assert second["outcome"] == "uncertain"
        assert second["attempt_id"] == world.scratch.submissions()[1]["token"]
        recorded = Repo.capture(world.root)

        world.cli.retry(iteration, second["attempt_id"], review, grant).refusal()
        world.cli.retry(iteration, first["attempt_id"], review, grant)

        assert world.jobs() == TWO
        assert Repo.capture(world.root) == recorded

    def test_a_failure_learned_by_recovery_can_be_retried(self, world: World) -> None:
        review, grant = world.authorized(REQUEST)
        world.cli.run(review, grant, "op-1", fault="die_after_ack")
        iteration = world.only_iteration()

        failed = world.cli.recover(iteration, fault="lookup_failed").json()

        [first] = failed["attempts"]
        assert failed["outcome"] == "failed"
        assert _out(world, first).read_bytes().startswith(b"partial")
        retried = world.cli.retry(iteration, first["attempt_id"], review, grant).json()
        assert [a["outcome"] for a in retried["attempts"]] == ["failed", "succeeded"]
        assert retried["attempts"][0] == first
        assert world.jobs() == TWO
        assert len(world.scratch.lookups()) == 1


def _head_moves(world: World, _review: dict, _grant: dict) -> tuple[dict, dict]:
    git(world.root, "commit", "--quiet", "--allow-empty", "-m", "head moves after the failure")
    return _review, _grant


def _input_replaced(world: World, review: dict, grant: dict) -> tuple[dict, dict]:
    (world.root / "inputs" / "source.txt").write_bytes(b"same name, different bytes\n")
    return review, grant


def _another_candidate(world: World, _review: dict, _grant: dict) -> tuple[dict, dict]:
    other = world.cli.review(OTHER_REQUEST).json()
    return other, grant_for(other)


def _widened_budget(_world: World, review: dict, grant: dict) -> tuple[dict, dict]:
    grant["budget"]["submissions"] = 2
    return review, grant


Reauthorize = Callable[[World, dict, dict], tuple[dict, dict]]


class TestRetryNeedsTheSameAuthority:
    @pytest.mark.parametrize(
        "change",
        [_head_moves, _input_replaced, _another_candidate, _widened_budget],
        ids=["head_moved", "input_replaced", "candidate_changed", "budget_widened"],
    )
    def test_a_stale_widened_or_different_grant_starts_nothing(
        self, world: World, change: Reauthorize
    ) -> None:
        review, grant, failed = _failed(world)
        [first] = failed["attempts"]
        review, grant = change(world, review, grant)
        recorded = Repo.capture(world.root)

        world.cli.retry(failed["iteration_id"], first["attempt_id"], review, grant).refusal()

        assert world.jobs() == 1
        assert Repo.capture(world.root) == recorded
        assert world.cli.show(failed["iteration_id"]).json() == failed

    @pytest.mark.parametrize("fault", ["", "die_after_submit"], ids=["succeeded", "uncertain"])
    def test_an_attempt_that_did_not_fail_cannot_be_retried(self, world: World, fault: str) -> None:
        review, grant = world.authorized(REQUEST)
        world.cli.run(review, grant, "op-1", fault=fault)
        iteration = world.only_iteration()
        [attempt] = world.cli.show(iteration).json()["attempts"]
        recorded = Repo.capture(world.root)

        world.cli.retry(iteration, attempt["attempt_id"], review, grant).refusal()

        assert world.jobs() == 1
        assert Repo.capture(world.root) == recorded


UNCHANGED_SETTINGS = {"sampler.cfg": 7.0, "sampler.steps": 20, "tint.strength": 0.0}


class TestDeliberateRepeatOfAnUnchangedVersion:
    def test_reviews_the_actual_settings_and_each_authorized_run_has_its_own_identities(
        self, world: World
    ) -> None:
        before = Repo.capture(world.root)

        review = world.cli.review_unchanged().json()

        assert review["base"]["commit"] == world.project.base != world.project.tip
        assert review["difference"]["files"] == []
        assert not review["difference"]["diff"].strip()
        assert review["targets"] == []
        assert review["blockers"] == []
        assert review["settings"] == UNCHANGED_SETTINGS
        assert review["seed"] == {"sampler.seed": 1234}
        assert [(i["slot"], i["path"]) for i in review["inputs"]] == [("source", "inputs/source.txt")]
        assert review["expected_work"] == {"submissions": 1, "replicas": 1, "outputs": 1}
        assert world.jobs() == 0
        assert not (world.root / "clo" / "output").exists()
        assert Repo.capture(world.root) == before
        grant = grant_for(review)

        first = world.cli.run(review, grant, "op-a").json()
        second = world.cli.run(review, grant, "op-b").json()

        expected = render_bytes(blob(world.root, world.project.base, PIPELINE), INPUT_BYTES)
        [one], [two] = first["attempts"], second["attempts"]
        assert first["actual"]["files"] == second["actual"]["files"] == []
        assert first["outcome"] == second["outcome"] == "succeeded"
        assert first["parent"]["commit"] == second["parent"]["commit"] == world.project.base
        assert (first["operation_id"], second["operation_id"]) == ("op-a", "op-b")
        assert first["iteration_id"] != second["iteration_id"]
        assert one["attempt_id"] != two["attempt_id"]
        assert [s["token"] for s in world.scratch.submissions()] == [
            one["attempt_id"],
            two["attempt_id"],
        ]
        assert _out(world, one) != _out(world, two)
        assert _out(world, one).read_bytes() == _out(world, two).read_bytes() == expected
        assert world.cli.show(first["iteration_id"]).json() == first
        assert world.cli.run(review, grant, "op-b").json() == second
        assert world.jobs() == TWO

    def test_an_edit_that_changes_nothing_stays_blocked_and_submits_nothing(
        self, world: World
    ) -> None:
        review = world.cli.review({"set": {"tint.strength": 0.0}}).json()

        assert review["difference"]["files"] == []
        assert "NO_CHANGE" in [b["code"] for b in review["blockers"]]
        world.cli.run(review, grant_for(review), "op-noop").refusal()
        assert world.jobs() == 0
