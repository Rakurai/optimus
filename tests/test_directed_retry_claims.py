"""A retry refused after its claim keeps every earlier attempt and the occupant of its location (#197, R3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.adapters.base import PlatformAdapter
from clo.adapters.registry import load_adapter
from clo.core.directed_retry import retry
from clo.models.manifest import Manifest
from tests.directed_support import PLATFORM_DIR, World, make_project
from tests.reference_platform.project import REQUEST, git


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(*make_project(tmp_path))


def test_an_occupied_output_location_refuses_the_retry_and_keeps_the_earlier_attempt(
    world: World,
) -> None:
    review, grant = world.authorized(REQUEST)
    failed = world.cli.run(review, grant, "op-1", fault="fail_with_partial").json()
    iteration = str(failed["iteration_id"])
    [first] = failed["attempts"]
    occupied = world.root / "clo" / "output" / iteration / f"{iteration}-attempt-002"
    occupied.mkdir(parents=True)
    (occupied / "theirs.txt").write_bytes(b"not an attempt's output")

    error = world.cli.retry(iteration, first["attempt_id"], review, grant).refusal()

    assert error["code"] == "OUTPUT_CLAIMED"
    shown = world.cli.show(iteration).json()
    [kept, refused] = shown["attempts"]
    assert kept == first
    assert refused["attempt_id"] == f"{iteration}-attempt-002"
    assert refused["outcome"] == "not_submitted"
    assert refused["submissions"] == []
    assert (occupied / "theirs.txt").read_bytes() == b"not an attempt's output"
    assert world.jobs() == 1

    world.cli.retry(iteration, first["attempt_id"], review, grant).json()

    assert world.jobs() == 1
    assert world.cli.show(iteration).json() == shown


def test_a_repeated_retry_that_loses_the_claim_returns_the_winners_attempt_and_submits_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    review, grant = world.authorized(REQUEST)
    failed = world.cli.run(review, grant, "op-1", fault="fail_with_partial").json()
    iteration = str(failed["iteration_id"])
    [first] = failed["attempts"]
    winner: dict = {}

    def second_process_first(manifest: Manifest) -> PlatformAdapter:
        winner.update(world.cli.retry(iteration, first["attempt_id"], review, grant).json())
        return load_adapter(manifest)

    monkeypatch.syspath_prepend(str(PLATFORM_DIR))
    monkeypatch.setenv("PYTHONPATH", str(PLATFORM_DIR))
    monkeypatch.setenv("REFERENCE_LEDGER", str(world.scratch.ledger))

    loser = retry(world.root, iteration, first["attempt_id"], review, grant, second_process_first)

    [kept, claimed] = winner["attempts"]
    assert kept == first
    assert (claimed["attempt_id"], claimed["outcome"]) == (f"{iteration}-attempt-002", "succeeded")
    assert loser.model_dump(mode="json") == winner
    assert world.cli.show(iteration).json() == winner
    assert [s["token"] for s in world.scratch.submissions()] == [
        first["attempt_id"],
        claimed["attempt_id"],
    ]
    leaves = sorted(p.name for p in (world.root / "clo" / "output" / iteration).iterdir())
    assert leaves == [first["attempt_id"], claimed["attempt_id"]]
    assert git(world.root, "rev-list", "--count", f"clo/directed/{iteration}") == "4"
