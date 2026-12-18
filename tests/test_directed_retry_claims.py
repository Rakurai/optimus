"""A retry refused after its claim keeps every earlier attempt and the occupant of its location (#197, R3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.directed_support import World, make_project
from tests.reference_platform.project import REQUEST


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
