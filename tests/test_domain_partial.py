"""When a report may settle as a partial batch, and when claiming one is not enough (#206, R1, R2, R4).

A stub platform stands at the ``run`` seam, as in ``test_domain_receipts``. A batch is partial only
when the platform says so explicitly, every replica has a clear receipt, every missing output
carries the platform's own terminal failure and at least one output file is really there. Every
other report settles exactly as the same claim of success would: a failure the platform's evidence
contradicts is ``failed``, a receipt set nothing can vouch for is ``uncertain``, and neither is
ever ``partial``. Reports are built inside each test so a missing vocabulary fails the test, not
the collection of the others.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from clo.core import domain
from clo.models.domain import DomainContext, ExecutionFacts, OutputSlot, Submission, Work
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest
from tests.test_domain_receipts import SEED, SETTINGS, Stub, realized, receipt

CRASH = "the sampler crashed after the job was accepted"
REFUSED = "the platform refused the submission"


def made(replica: int, name: str = "", file: str | None = None) -> OutputSlot:
    """An output slot with a decoded file."""
    return OutputSlot(slot=name or f"replica-{replica}", replica=replica, file=file or f"out/{replica}.txt")


def lost(replica: int, reason: str | None = CRASH, name: str = "") -> OutputSlot:
    """An output slot with no file, explained by ``reason`` or, when that is ``None``, by nothing."""
    return OutputSlot(slot=name or f"replica-{replica}", replica=replica, file=None, failure=reason)


def report(
    receipts: list[Submission],
    slots: list[OutputSlot],
    *,
    outcome: str = "partial",
    replicas: int = 2,
    files: list[str] | None = None,
    settings: dict[str, object] | None = None,
) -> RunnerOutput:
    facts = ExecutionFacts(
        outcome=outcome,  # type: ignore[arg-type]
        settings=SETTINGS if settings is None else settings,
        seed=SEED,
        submissions=receipts,
        seeds=[realized(r, "sampler.seed", 0) for r in range(replicas)],
        outputs=slots,
        files=files or [],
    )
    return RunnerOutput(exit_code=0, stdout="", stderr="", execution=facts)


def settle(
    tmp_path: Path,
    manifest_data: dict[str, object],
    output: RunnerOutput,
    *,
    jobs: int = 2,
    replicas: int = 2,
    outputs: int = 2,
) -> tuple[domain.Executed, Stub]:
    assert output.execution is not None
    (tmp_path / "out").mkdir(exist_ok=True)
    for slot in output.execution.outputs:
        if slot.file and slot.file != "out/gone.txt":
            (tmp_path / slot.file).write_text(f"bytes of {slot.slot}")
    (tmp_path / "unrelated.txt").write_text("not the platform's evidence")
    context = DomainContext(
        base_commit=None,
        candidate_digest="digest",
        inputs=[],
        targets=[],
        settings=SETTINGS,
        seed=SEED,
        facts={},
        limits=Work(submissions=jobs, replicas=replicas, outputs=outputs),
    )
    stub = Stub(output)
    config = ExecutionConfig(policy_path=tmp_path / "policy.yaml", trace_dir=tmp_path / "traces")
    done = domain.execute(
        tmp_path,
        tmp_path / "out",
        stub,
        tmp_path,
        Manifest.model_validate(manifest_data),
        config,
        context,
    )
    return done, stub


def _two_jobs() -> RunnerOutput:
    return report([receipt(0, "job-1"), receipt(1, "job-2")], [made(0), lost(1)])


def _second_rejected() -> RunnerOutput:
    rejected = receipt(1, None, "rejected")
    return report([receipt(0, "job-1"), rejected], [made(0), lost(1, REFUSED)])


def _two_named_outputs_on_one_replica() -> RunnerOutput:
    slots = [made(0, "image", "out/0.txt"), lost(0, CRASH, "mask")]
    return report([receipt(0, "job-1")], slots, replicas=1)


@pytest.mark.parametrize(
    ("build", "jobs", "replicas", "reasons"),
    [
        pytest.param(_two_jobs, 2, 2, [None, CRASH], id="acknowledged_runtime_failure"),
        pytest.param(_second_rejected, 2, 2, [None, REFUSED], id="known_rejection_of_a_replica"),
        pytest.param(
            _two_named_outputs_on_one_replica, 1, 1, [None, CRASH], id="one_receipt_two_slots"
        ),
    ],
)
def test_an_explicit_partial_batch_settles_as_partial_and_keeps_every_member(
    tmp_path: Path,
    sample_manifest_data: dict[str, object],
    build: Callable[[], RunnerOutput],
    jobs: int,
    replicas: int,
    reasons: list[str | None],
) -> None:
    output = build()

    done, stub = settle(
        tmp_path, sample_manifest_data, output, jobs=jobs, replicas=replicas, outputs=2
    )

    assert (done.outcome, done.detail) == ("partial", None)
    assert done.facts == output.execution
    assert done.facts is not None and [o.failure for o in done.facts.outputs] == reasons
    available = [o.file for o in done.facts.outputs if o.file]
    assert [(f.path, f.status) for f in done.files] == [(path, "verified") for path in available]
    assert stub.calls == 1


def _naked_gap() -> RunnerOutput:
    return report([receipt(0, "job-1"), receipt(1, "job-2")], [made(0), lost(1, None)])


def _unknown_acknowledgement() -> RunnerOutput:
    unknown = receipt(1, None, "unknown")
    return report([receipt(0, "job-1"), unknown], [made(0), lost(1)])


def _no_receipt_for_the_failed_replica() -> RunnerOutput:
    return report([receipt(0, "job-1")], [made(0), lost(1)])


def _rejection_with_a_job_reference() -> RunnerOutput:
    return report([receipt(0, "job-1"), receipt(1, "job-2", "rejected")], [made(0), lost(1)])


def _accepted_without_an_identity() -> RunnerOutput:
    return report([receipt(0, "job-1"), receipt(1, None)], [made(0), lost(1)])


def _two_receipts_for_one_replica() -> RunnerOutput:
    receipts = [receipt(0, "job-1"), receipt(1, None, "rejected"), receipt(1, "job-2")]
    return report(receipts, [made(0), lost(1)])


def _foreign_evidence() -> RunnerOutput:
    return report(
        [receipt(0, "job-1"), receipt(1, "job-2")], [made(0), lost(1)], files=["unrelated.txt"]
    )


def _settings_other_than_reviewed() -> RunnerOutput:
    return report(
        [receipt(0, "job-1"), receipt(1, "job-2")],
        [made(0), lost(1)],
        settings={"tint.strength": 0.9},
    )


def _success_claimed_with_a_failed_slot() -> RunnerOutput:
    receipts = [receipt(0, "job-1"), receipt(1, "job-2")]
    return report(receipts, [made(0), lost(1)], outcome="succeeded")


def _nothing_decoded() -> RunnerOutput:
    return report([receipt(0, "job-1"), receipt(1, "job-2")], [lost(0), lost(1)])


def _reported_file_is_not_there() -> RunnerOutput:
    gone = made(0, file="out/gone.txt")
    return report([receipt(0, "job-1"), receipt(1, "job-2")], [gone, lost(1)])


def _more_slots_than_authorized() -> RunnerOutput:
    receipts = [receipt(0, "job-1"), receipt(1, "job-2")]
    return report(receipts, [made(0), lost(1), lost(1, CRASH, "extra")])


@pytest.mark.parametrize(
    ("build", "jobs", "outcome"),
    [
        pytest.param(_naked_gap, 2, "failed", id="a_gap_nobody_explains"),
        pytest.param(_unknown_acknowledgement, 2, "uncertain", id="unknown_acknowledgement"),
        pytest.param(_no_receipt_for_the_failed_replica, 2, "uncertain", id="missing_receipt"),
        pytest.param(_rejection_with_a_job_reference, 2, "uncertain", id="rejection_with_a_job"),
        pytest.param(_accepted_without_an_identity, 2, "uncertain", id="accepted_without_identity"),
        pytest.param(_two_receipts_for_one_replica, 2, "uncertain", id="duplicate_receipts"),
        pytest.param(_two_jobs, 1, "uncertain", id="more_jobs_than_authorized"),
        pytest.param(_foreign_evidence, 2, "failed", id="evidence_outside_the_leaf"),
        pytest.param(_settings_other_than_reviewed, 2, "failed", id="other_settings"),
        pytest.param(_success_claimed_with_a_failed_slot, 2, "failed", id="success_with_a_failure"),
        pytest.param(_nothing_decoded, 2, "failed", id="no_output_to_compare"),
        pytest.param(_reported_file_is_not_there, 2, "failed", id="reported_file_absent"),
        pytest.param(_more_slots_than_authorized, 2, "failed", id="unauthorized_slot"),
    ],
)
def test_claiming_a_partial_batch_does_not_excuse_what_would_not_settle_as_success(
    tmp_path: Path,
    sample_manifest_data: dict[str, object],
    build: Callable[[], RunnerOutput],
    jobs: int,
    outcome: str,
) -> None:
    output = build()

    done, stub = settle(tmp_path, sample_manifest_data, output, jobs=jobs, outputs=2)

    assert done.outcome == outcome
    assert done.detail
    assert done.facts == output.execution
    assert stub.calls == 1


STOPPED = "the batch stopped before this replica was submitted"


def stopped(
    *,
    receipts: list[Submission] | None = None,
    slots: list[OutputSlot] | None = None,
    outcome: str = "failed",
) -> RunnerOutput:
    """Four replicas planned: the first accepted and decoded, the second explicitly rejected with
    no job reference, and the other two never submitted, so they hold no receipt at all."""
    return report(
        [receipt(0, "job-1"), receipt(1, None, "rejected")] if receipts is None else receipts,
        [made(0), lost(1, REFUSED), lost(2, STOPPED), lost(3, STOPPED)] if slots is None else slots,
        outcome=outcome,
        replicas=4,
    )


def settle_four(
    tmp_path: Path, manifest_data: dict[str, object], output: RunnerOutput, *, jobs: int = 4
) -> tuple[domain.Executed, Stub]:
    return settle(tmp_path, manifest_data, output, jobs=jobs, replicas=4, outputs=4)


def test_a_platform_failure_after_one_job_and_a_rejection_is_a_known_failure_that_keeps_every_member(
    tmp_path: Path, sample_manifest_data: dict[str, object]
) -> None:
    output = stopped()

    done, stub = settle_four(tmp_path, sample_manifest_data, output)

    assert done.outcome == "failed"
    assert done.facts == output.execution
    assert done.facts is not None
    assert [(s.replica, s.reference, s.state) for s in done.facts.submissions] == [
        (0, "job-1", "accepted"),
        (1, None, "rejected"),
    ]
    assert [(o.replica, o.file, o.failure) for o in done.facts.outputs] == [
        (0, "out/0.txt", None),
        (1, None, REFUSED),
        (2, None, STOPPED),
        (3, None, STOPPED),
    ]
    assert [(f.path, f.status) for f in done.files] == [("out/0.txt", "verified")]
    assert stub.calls == 1


def _unknown_instead_of_a_rejection() -> RunnerOutput:
    return stopped(receipts=[receipt(0, "job-1"), receipt(1, None, "unknown")])


def _job_reference_on_the_rejected_replica() -> RunnerOutput:
    return stopped(receipts=[receipt(0, "job-1"), receipt(1, "job-2", "rejected")])


def _first_job_accepted_without_an_identity() -> RunnerOutput:
    return stopped(receipts=[receipt(0, None), receipt(1, None, "rejected")])


def _accepted_job_with_no_output_slot() -> RunnerOutput:
    return stopped(slots=[lost(1, REFUSED), lost(2, STOPPED), lost(3, STOPPED)])


def _output_for_the_rejected_replica() -> RunnerOutput:
    return stopped(slots=[made(0), made(1), lost(2, STOPPED), lost(3, STOPPED)])


def _output_for_a_never_submitted_replica() -> RunnerOutput:
    return stopped(slots=[made(0), lost(1, REFUSED), made(2), lost(3, STOPPED)])


def _accepted_job_with_an_unexplained_gap() -> RunnerOutput:
    return stopped(slots=[lost(0, None), lost(1, REFUSED), lost(2, STOPPED), lost(3, STOPPED)])


@pytest.mark.parametrize(
    ("build", "jobs"),
    [
        pytest.param(_unknown_instead_of_a_rejection, 4, id="unknown_acknowledgement"),
        pytest.param(_job_reference_on_the_rejected_replica, 4, id="rejection_with_a_job"),
        pytest.param(_first_job_accepted_without_an_identity, 4, id="accepted_without_identity"),
        pytest.param(stopped, 1, id="work_beyond_the_authorized_submissions"),
        pytest.param(_accepted_job_with_no_output_slot, 4, id="job_without_terminal_evidence"),
        pytest.param(_output_for_the_rejected_replica, 4, id="output_from_a_rejected_replica"),
        pytest.param(
            _output_for_a_never_submitted_replica, 4, id="output_from_a_never_submitted_replica"
        ),
        pytest.param(
            _accepted_job_with_an_unexplained_gap, 4, id="accepted_job_with_an_unexplained_gap"
        ),
    ],
)
def test_a_failure_without_the_evidence_of_a_known_rejection_stays_uncertain(
    tmp_path: Path,
    sample_manifest_data: dict[str, object],
    build: Callable[[], RunnerOutput],
    jobs: int,
) -> None:
    output = build()

    done, stub = settle_four(tmp_path, sample_manifest_data, output, jobs=jobs)

    assert done.outcome == "uncertain"
    assert done.detail
    assert done.facts == output.execution
    assert stub.calls == 1


@pytest.mark.parametrize("outcome", ["partial", "succeeded"])
def test_the_same_stop_claimed_as_anything_but_a_failure_is_not_believed(
    tmp_path: Path, sample_manifest_data: dict[str, object], outcome: str
) -> None:
    output = stopped(outcome=outcome)

    done, _ = settle_four(tmp_path, sample_manifest_data, output)

    assert done.outcome == "uncertain"
