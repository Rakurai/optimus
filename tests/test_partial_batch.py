"""A settled batch with failed members, through every driver of the reference platform (#206, R1-R5).

Separate ``clo`` processes, a real Git project and the offline reference platform, whose ledger
counts what it really took, refused and was asked to score whatever Optimus recorded. The platform
decides which member fails through ``REFERENCE_MEMBER`` and states its own reason, so the expected
reasons, bytes and counts come from the platform's documented behavior and not from Optimus.
``partial`` and an output slot's ``failure`` are provisional spelling like the rest of the JSON.

Controls with no failed member come first and must stay green. Reports that claim ``partial``
without the evidence for it end exactly where the same claim of success would end, and are never
assessed. Tests of the receipt rules alone are in ``test_domain_partial``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from clo.core.git_ops import get_experiment_log
from tests.directed_support import (
    PLATFORM_DIR,
    Cli,
    Completed,
    Scratch,
    World,
    blob,
    grant_for,
    make_project,
)
from tests.git_record_support import Plugin, experiment_branch
from tests.reference_platform.project import INPUT_BYTES, build
from tests.reference_platform.refplatform import (
    OUTPUT_REASON,
    PIPELINE,
    REJECT_REASON,
    RUNTIME_REASON,
    STOP_REASON,
    STOPPED,
    dump,
    render_bytes,
)
from tests.test_shared_domain import RUN_ID, Search, _plain_copy, controls

TWO_JOBS = {"set": {"tint.strength": 0.2, "sampler.replicas": 2, "sampler.dispatch": "per_replica"}}
ONE_JOB = {"set": {"tint.strength": 0.2, "sampler.replicas": 2}}
TWO_NAMED_OUTPUTS = {"set": {"tint.strength": 0.2, "sampler.outputs": 2}}
FOUR_JOBS = {"set": {"tint.strength": 0.2, "sampler.replicas": 4, "sampler.dispatch": "per_replica"}}


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(*make_project(tmp_path))


def authorize(
    world: World, request: dict[str, object], op: str, member: str = "", fault: str = ""
) -> tuple[dict, dict, Completed]:
    """Review ``request``, authorize exactly it and run it once with the platform's ``member``."""
    review = world.cli.review(request).json()
    grant = grant_for(review)
    env = {"REFERENCE_MEMBER": member} if member else {}
    return review, grant, world.cli.run(review, grant, op, fault=fault, extra_env=env)


def reviewed_render(world: World, request: dict[str, object]) -> bytes:
    """The bytes the platform renders for ``request``: its rule applied to the edited pipeline."""
    document = json.loads(blob(world.root, world.project.base, PIPELINE))
    for dotted, value in request["set"].items():  # type: ignore[attr-defined]
        node, _, key = dotted.partition(".")
        document["nodes"][node][key] = value
    return render_bytes(dump(document).encode(), INPUT_BYTES)


def outputs_of(document: dict) -> list[tuple[str, bool, str | None]]:
    return [(o["slot"], o["file"] is not None, o["failure"]) for o in document["attempts"][0]["outputs"]]


def test_two_jobs_for_two_replicas_with_every_output_are_a_complete_success(world: World) -> None:
    _, _, ran = authorize(world, TWO_JOBS, "op-control")

    document = ran.json()

    assert document["outcome"] == "succeeded"
    assert [(o["slot"], o["file"] is not None) for o in document["attempts"][0]["outputs"]] == [
        ("replica-0", True),
        ("replica-1", True),
    ]
    assert [s["state"] for s in document["attempts"][0]["submissions"]] == ["accepted"] * 2
    assert world.jobs() == 2  # noqa: PLR2004
    assert world.scratch.rejections() == []


def test_one_job_with_two_named_outputs_on_one_replica_is_a_complete_success(world: World) -> None:
    _, _, ran = authorize(world, TWO_NAMED_OUTPUTS, "op-control")

    document = ran.json()

    assert document["outcome"] == "succeeded"
    outputs = document["attempts"][0]["outputs"]
    assert [(o["slot"], o["file"] is not None) for o in outputs] == [
        ("replica-0.image", True),
        ("replica-0.mask", True),
    ]
    assert len(document["attempts"][0]["submissions"]) == 1
    assert world.jobs() == 1


@dataclass(frozen=True)
class Scenario:
    request: dict[str, object]
    member: str
    slots: list[tuple[str, bool, str | None]]
    receipts: list[tuple[int, str]]
    jobs: int
    rejected: int


SCENARIOS = [
    pytest.param(
        Scenario(
            TWO_JOBS, "runtime_failure",
            [("replica-0", True, None), ("replica-1", False, RUNTIME_REASON)],
            [(0, "accepted"), (1, "accepted")], 2, 0,
        ),
        id="acknowledged_runtime_failure",
    ),
    pytest.param(
        Scenario(
            TWO_JOBS, "rejected",
            [("replica-0", True, None), ("replica-1", False, REJECT_REASON)],
            [(0, "accepted"), (1, "rejected")], 1, 1,
        ),
        id="known_rejection_of_a_replica",
    ),
    pytest.param(
        Scenario(
            TWO_NAMED_OUTPUTS, "output_failed",
            [("replica-0.image", True, None), ("replica-0.mask", False, OUTPUT_REASON)],
            [(0, "accepted")], 1, 0,
        ),
        id="one_receipt_covers_a_verified_and_a_failed_slot",
    ),
]  # fmt: skip


class TestDirectedPartialBatch:
    @pytest.mark.parametrize("scenario", SCENARIOS)
    def test_it_is_retained_unscored_with_every_member_and_reopens_after_restart(
        self, world: World, scenario: Scenario
    ) -> None:
        review, grant, ran = authorize(world, scenario.request, "op-1", scenario.member)

        document = ran.json()

        attempt = document["attempts"][0]
        assert document["outcome"] == "partial"
        assert outputs_of(document) == scenario.slots
        assert [(s["replica"], s["state"]) for s in attempt["submissions"]] == scenario.receipts
        assert [s["reference"] is None for s in attempt["submissions"]] == [
            state == "rejected" for _, state in scenario.receipts
        ]
        assert [(s["replica"], s["value"]) for s in attempt["seeds"]] == [
            (replica, 1234) for replica, _ in scenario.receipts
        ]
        assert attempt["reported_settings"] == review["settings"]
        assert attempt["reported_seed"] == review["seed"]
        assert (len(world.scratch.submissions()), len(world.scratch.rejections())) == (
            scenario.jobs,
            scenario.rejected,
        )
        assert world.scratch.evaluations() == []
        first = next(o for o in attempt["outputs"] if o["file"])
        assert (world.root / first["file"]).read_bytes() == reviewed_render(world, scenario.request)

        world.scratch.discard_temporary_storage(world.root)
        reopened = world.cli.show(document["iteration_id"]).json()
        assert reopened["attempts"] == document["attempts"]

        (world.root / first["file"]).unlink()
        later = world.cli.show(document["iteration_id"]).json()
        assert later["outcome"] == "partial"
        assert outputs_of(later) == scenario.slots
        statuses = {f["path"]: f["status"] for f in later["attempts"][0]["files"]}
        assert statuses.pop(first["file"]) == "missing"
        assert set(statuses.values()) == {"verified"}

        again = world.cli.run(review, grant, "op-1").json()
        assert again["outcome"] == "partial"
        assert (len(world.scratch.submissions()), len(world.scratch.rejections())) == (
            scenario.jobs,
            scenario.rejected,
        )

    def test_the_text_report_names_the_partial_outcome_and_each_failure_reason(
        self, world: World
    ) -> None:
        document = authorize(world, TWO_JOBS, "op-1", "runtime_failure")[2].json()

        shown = world.cli("direct", "show", "--iteration", document["iteration_id"])

        assert shown.code == 0, shown.stderr
        assert "PARTIAL" in shown.stdout
        assert RUNTIME_REASON in shown.stdout

    def test_the_text_report_keeps_a_lost_file_apart_from_a_slot_that_failed_at_execution(
        self, world: World
    ) -> None:
        document = authorize(world, TWO_JOBS, "op-1", "runtime_failure")[2].json()
        [kept] = [o["file"] for o in document["attempts"][0]["outputs"] if o["file"]]
        (world.root / kept).unlink()

        shown = world.cli("direct", "show", "--iteration", document["iteration_id"])

        lines = shown.stdout.splitlines()
        assert f"  replica-0: {kept} (file lost or changed locally since)" in lines
        assert f"  replica-1: (no file) failed at execution: {RUNTIME_REASON}" in lines
        assert world.scratch.evaluations() == []

    def test_it_is_not_a_known_failure_to_retry_and_nothing_is_resubmitted(
        self, world: World
    ) -> None:
        review, grant, ran = authorize(world, TWO_JOBS, "op-1", "runtime_failure")
        document = ran.json()
        attempt = document["attempts"][0]["attempt_id"]

        retried = world.cli.retry(document["iteration_id"], attempt, review, grant)

        assert retried.refusal()["code"] == "RETRY_REFUSED"
        assert world.jobs() == 2  # noqa: PLR2004


class TestClaimingPartialIsNotEnough:
    def test_a_gap_nobody_explains_is_a_failure_that_is_never_assessed(self, world: World) -> None:
        review, grant, ran = authorize(world, ONE_JOB, "op-1", "naked_gap")

        document = ran.json()

        assert document["outcome"] == "failed"
        assert outputs_of(document) == [("replica-0", True, None), ("replica-1", False, None)]
        assert any(f["status"] == "verified" for f in document["attempts"][0]["files"])
        assert world.cli.run(review, grant, "op-1").json()["outcome"] == "failed"
        assert world.jobs() == 1
        assert world.scratch.evaluations() == []

    def test_an_unanswered_replica_is_uncertain_and_never_submitted_again(
        self, world: World
    ) -> None:
        review, grant, ran = authorize(world, TWO_JOBS, "op-1", "unknown_ack")

        document = ran.json()

        assert document["outcome"] == "uncertain"
        assert [s["state"] for s in document["attempts"][0]["submissions"]] == ["accepted", "unknown"]
        assert world.jobs() == 2  # noqa: PLR2004
        assert world.cli.run(review, grant, "op-1").json()["outcome"] == "uncertain"
        attempt = document["attempts"][0]["attempt_id"]
        retried = world.cli.retry(document["iteration_id"], attempt, review, grant)
        assert retried.refusal()["code"] == "RETRY_REFUSED"
        assert world.jobs() == 2  # noqa: PLR2004
        assert world.scratch.evaluations() == []


STOPPED_SLOTS = [
    ("replica-0", True, None),
    ("replica-1", False, REJECT_REASON),
    ("replica-2", False, STOP_REASON),
    ("replica-3", False, STOP_REASON),
]


class TestStoppedAfterARejection:
    """Four replicas planned, one job finished, the second refused and the other two never sent
    (#233, R1-R3). The platform reports a failure, so nothing here is partial or measured."""

    def test_it_is_a_retained_failure_that_keeps_the_rejection_and_the_unsent_replicas_apart(
        self, world: World
    ) -> None:
        review, grant, ran = authorize(world, FOUR_JOBS, "op-1", STOPPED)

        document = ran.json()

        attempt = document["attempts"][0]
        assert document["outcome"] == "failed"
        assert outputs_of(document) == STOPPED_SLOTS
        assert [(s["replica"], s["state"], s["reference"] is None) for s in attempt["submissions"]] == [
            (0, "accepted", False),
            (1, "rejected", True),
        ]
        assert (len(world.scratch.submissions()), len(world.scratch.rejections())) == (1, 1)
        assert world.scratch.evaluations() == []
        first = next(o["file"] for o in attempt["outputs"] if o["file"])
        assert (world.root / first).read_bytes() == reviewed_render(world, FOUR_JOBS)

        world.scratch.discard_temporary_storage(world.root)
        reopened = world.cli.show(document["iteration_id"]).json()
        assert reopened["attempts"] == document["attempts"]
        (world.root / first).unlink()
        later = world.cli.show(document["iteration_id"]).json()
        assert (later["outcome"], outputs_of(later)) == ("failed", STOPPED_SLOTS)
        assert {f["path"]: f["status"] for f in later["attempts"][0]["files"]}[first] == "missing"

        again = world.cli.run(review, grant, "op-1").json()
        assert again["outcome"] == "failed"
        assert (len(world.scratch.submissions()), len(world.scratch.rejections())) == (1, 1)
        assert world.scratch.evaluations() == []

    def test_a_missing_reply_for_the_second_replica_is_still_uncertain_and_not_resubmitted(
        self, world: World
    ) -> None:
        review, grant, ran = authorize(world, FOUR_JOBS, "op-1", "unknown_ack")

        assert ran.json()["outcome"] == "uncertain"
        assert world.cli.run(review, grant, "op-1").json()["outcome"] == "uncertain"
        assert world.scratch.evaluations() == []


def test_a_lost_reply_after_a_known_job_recovers_as_partial_without_submitting_again(
    world: World,
) -> None:
    died = authorize(world, ONE_JOB, "op-1", "runtime_failure", fault="die_after_ack")[2]
    assert died.code != 0
    iteration = world.only_iteration()
    assert world.cli.show(iteration).json()["outcome"] == "uncertain"

    recovered = world.cli.recover(iteration).json()

    attempt = recovered["attempts"][0]
    assert recovered["outcome"] == "partial"
    assert outputs_of(recovered) == [("replica-0", True, None), ("replica-1", False, RUNTIME_REASON)]
    assert [(s["replica"], s["state"]) for s in attempt["submissions"]] == [
        (0, "accepted"),
        (1, "accepted"),
    ]
    [first] = [o["file"] for o in attempt["outputs"] if o["file"]]
    assert (world.root / first).read_bytes() == reviewed_render(world, ONE_JOB)
    assert (world.jobs(), len(world.scratch.lookups())) == (1, 1)
    assert world.scratch.evaluations() == []
    again = world.cli.recover(iteration).json()
    assert again["attempts"] == recovered["attempts"]
    assert world.cli.show(iteration).json()["attempts"] == recovered["attempts"]
    assert (world.jobs(), len(world.scratch.lookups())) == (1, 1)


def standalone(tmp_path: Path, **settings: object) -> tuple[Cli, Scratch, Path]:
    """A plain copy of the project whose working pipeline holds the tint and ``settings``."""
    cli, scratch, copy = _plain_copy(tmp_path)
    document = json.loads((copy / PIPELINE).read_text())
    for dotted, value in {"sampler.replicas": 2, **settings}.items():
        node, _, key = dotted.partition(".")
        document["nodes"][node][key] = value
    (copy / PIPELINE).write_text(dump(document))
    return cli, scratch, copy


class TestStandaloneAssessmentOfTheAvailableSubset:
    def test_the_available_output_is_scored_once_and_the_failed_replica_leaves_no_file(
        self, tmp_path: Path
    ) -> None:
        cli, scratch, copy = standalone(tmp_path)

        done = cli("evaluate", "-o", "json", extra_env={"REFERENCE_MEMBER": "runtime_failure"})

        assert done.json()["aggregate_metrics"] == {"score": 0.8}
        assert (len(scratch.submissions()), len(scratch.evaluations())) == (1, 1)
        names = sorted(p.name for p in (copy / "clo" / "output").rglob("*") if p.is_file())
        assert "out.txt" in names
        assert "out-1.txt" not in names

    def test_a_valid_zero_is_still_a_measurement(self, tmp_path: Path) -> None:
        cli, scratch, _ = standalone(tmp_path, **{"tint.strength": 1.0})

        done = cli("evaluate", "-o", "json", extra_env={"REFERENCE_MEMBER": "runtime_failure"})

        assert done.json()["aggregate_metrics"] == {"score": 0.0}
        assert len(scratch.evaluations()) == 1

    def test_a_missing_metric_is_reported_not_invented(self, tmp_path: Path) -> None:
        cli, scratch, _ = standalone(tmp_path)
        env = {"REFERENCE_MEMBER": "runtime_failure", "REFERENCE_EVAL": "no_metric"}

        done = cli("evaluate", "-o", "json", extra_env=env)

        assert done.refusal()["code"] == "NO_MEASUREMENT"
        assert len(scratch.submissions()) == 1

    def test_the_platform_decides_whether_a_partial_result_is_comparable(
        self, tmp_path: Path
    ) -> None:
        cli, scratch, copy = standalone(tmp_path)
        env = {"REFERENCE_MEMBER": "runtime_failure", "REFERENCE_COMPARE": "declines_partial"}

        done = cli("evaluate", "-o", "json", extra_env=env)

        refusal = done.refusal()
        assert (refusal["code"], refusal["message"]) == (
            "RUN_FAILED",
            "The runner produced no comparable output",
        )
        assert (len(scratch.submissions()), len(scratch.evaluations())) == (1, 0)
        assert sorted((copy / "clo" / "output").rglob("out.txt"))

    @pytest.mark.parametrize(
        ("member", "settings", "code", "jobs"),
        [
            pytest.param("naked_gap", {}, "RUN_FAILED", 1, id="a_gap_nobody_explains"),
            pytest.param(
                "unknown_ack",
                {"sampler.dispatch": "per_replica"},
                "PLATFORM_FAILED",
                2,
                id="an_unanswered_replica",
            ),
        ],
    )
    def test_a_claim_of_partial_without_its_evidence_is_never_scored(
        self, tmp_path: Path, member: str, settings: dict[str, object], code: str, jobs: int
    ) -> None:
        cli, scratch, _ = standalone(tmp_path, **settings)

        done = cli("evaluate", "-o", "json", extra_env={"REFERENCE_MEMBER": member})

        assert done.refusal()["code"] == code
        assert (len(scratch.submissions()), len(scratch.evaluations())) == (jobs, 0)


def test_standalone_reports_the_stop_as_a_known_execution_failure_and_never_scores_it(
    tmp_path: Path,
) -> None:
    cli, scratch, copy = standalone(tmp_path, **{"sampler.replicas": 4, "sampler.dispatch": "per_replica"})

    done = cli("evaluate", "-o", "json", extra_env={"REFERENCE_MEMBER": STOPPED})

    assert done.refusal()["code"] == "RUN_FAILED"
    assert (len(scratch.submissions()), len(scratch.rejections()), len(scratch.evaluations())) == (1, 1, 0)
    assert sorted(p.name for p in (copy / "clo" / "output").rglob("out*.txt")) == ["out.txt"]


def policy(path: Path, targets: list[str], submissions: int) -> Path:
    """The caller's grant for two replicas and two outputs, written outside the editor's reach."""
    path.write_text(
        "objective:\n  primary_metric: score\n"
        "stop_conditions:\n  max_iterations: 1\n  max_abandoned_iterations: 1\n  check_retry_cap: 1\n"
        f"grant:\n  targets: [{', '.join(targets)}]\n"
        f"  work: {{submissions: {submissions}, replicas: 2, outputs: 2}}\n"
    )
    return path


@pytest.fixture
def search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Search:
    project = build(tmp_path / "search-project")
    scratch = Scratch(tmp_path / "search-scratch")
    monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))
    monkeypatch.syspath_prepend(str(PLATFORM_DIR))
    granted = policy(tmp_path / "search-policy.yaml", ["tint.strength", "sampler.replicas"], 1)
    return Search(project, Plugin(project.root, tmp_path / "unused"), scratch, granted)


class TestScriptedSearch:
    def test_a_partial_candidate_is_measured_on_its_available_subset(
        self, search: Search, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("REFERENCE_MEMBER", "runtime_failure")

        scripted, done = search.run(controls({"tint.strength": 0.2, "sampler.replicas": 2}))

        assert done.exit_code == 0, done.stderr
        assert scripted.kinds("exp-001") == ["opening", "evaluation"]
        (record,) = get_experiment_log(experiment_branch(RUN_ID), cwd=search.project.root)
        assert record.primary_after == 0.8  # noqa: PLR2004
        assert (len(search.scratch.submissions()), len(search.scratch.evaluations())) == (2, 2)
        [kept] = search.leaf_files(".clo-attempt.json")
        attempt = json.loads(kept.read_text())["attempt"]
        assert attempt["outcome"] == "partial"
        assert [(o["file"] is not None, o["failure"]) for o in attempt["outputs"]] == [
            (True, None),
            (False, RUNTIME_REASON),
        ]
        assert [p.name for p in search.leaf_files("out*.txt")] == ["out.txt"]

    def test_an_unanswered_replica_halts_the_search_and_is_never_assessed_or_resubmitted(
        self, search: Search, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        targets = ["tint.strength", "sampler.replicas", "sampler.dispatch"]
        policy(search.policy, targets, 2)
        monkeypatch.setenv("REFERENCE_MEMBER", "unknown_ack")
        edit = controls({"tint.strength": 0.2, "sampler.replicas": 2, "sampler.dispatch": "per_replica"})

        scripted, done = search.run(edit)

        assert done.exit_code == 2  # noqa: PLR2004
        assert scripted.kinds("exp-001") == ["opening"]
        assert get_experiment_log(experiment_branch(RUN_ID), cwd=search.project.root) == []
        assert (len(search.scratch.submissions()), len(search.scratch.evaluations())) == (3, 1)
