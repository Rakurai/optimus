"""Controls beside ``test_domain_partial`` for work and evidence a partial claim must not excuse
(#206, R2, R4).

A rejection spends an authorized submission like an accepted job does, and a slot that has both a
file and a failure contradicts itself whatever outcome the platform claims.
"""

from __future__ import annotations

from pathlib import Path

from clo.models.evaluation import RunnerOutput
from tests.test_domain_partial import CRASH, REFUSED, lost, made, report, settle
from tests.test_domain_receipts import receipt


def _contradictory_slot() -> RunnerOutput:
    both = made(1).model_copy(update={"failure": CRASH})
    return report([receipt(0, "job-1"), receipt(1, "job-2")], [made(0), both])


def test_a_rejection_counts_against_the_authorized_submissions(
    tmp_path: Path, sample_manifest_data: dict[str, object]
) -> None:
    output = report([receipt(0, "job-1"), receipt(1, None, "rejected")], [made(0), lost(1, REFUSED)])

    done, stub = settle(tmp_path, sample_manifest_data, output, jobs=1)

    assert done.outcome == "uncertain"
    assert done.detail is not None and "beyond the 1 authorized" in done.detail
    assert done.facts == output.execution
    assert stub.calls == 1


def test_a_replica_whose_submission_was_rejected_has_no_output_file(
    tmp_path: Path, sample_manifest_data: dict[str, object]
) -> None:
    output = report(
        [receipt(0, "job-1"), receipt(1, None, "rejected")], [made(0), made(1)]
    )

    done, _ = settle(tmp_path, sample_manifest_data, output)

    assert done.outcome == "uncertain"
    assert done.detail is not None and "rejected" in done.detail


def test_a_rejected_replica_needs_a_failed_output_of_its_own(
    tmp_path: Path, sample_manifest_data: dict[str, object]
) -> None:
    receipts = [receipt(0, "job-1"), receipt(1, None, "rejected")]
    output = report(receipts, [made(0), lost(0, CRASH, "mask")])

    done, _ = settle(tmp_path, sample_manifest_data, output)

    assert done.outcome == "failed"
    assert done.detail is not None and "rejected a replica" in done.detail


def test_a_slot_with_both_a_file_and_a_failure_is_never_partial(
    tmp_path: Path, sample_manifest_data: dict[str, object]
) -> None:
    output = _contradictory_slot()

    done, _ = settle(tmp_path, sample_manifest_data, output)

    assert done.outcome == "failed"
    assert done.detail is not None and "both a file and a failure" in done.detail
    assert done.facts == output.execution


def test_a_slot_with_both_a_file_and_a_failure_is_not_a_success_either(
    tmp_path: Path, sample_manifest_data: dict[str, object]
) -> None:
    both = made(0).model_copy(update={"failure": CRASH})
    output = report(
        [receipt(0, "job-1"), receipt(1, "job-2")], [both, made(1)], outcome="succeeded"
    )

    done, _ = settle(tmp_path, sample_manifest_data, output)

    assert done.outcome == "failed"
    assert done.detail is not None and "both a file and a failure" in done.detail


def test_a_blank_failure_explains_nothing(
    tmp_path: Path, sample_manifest_data: dict[str, object]
) -> None:
    output = report([receipt(0, "job-1"), receipt(1, "job-2")], [made(0), lost(1, "  ")])

    done, _ = settle(tmp_path, sample_manifest_data, output)

    assert done.outcome == "failed"


def test_a_partial_claim_with_every_output_present_is_not_believed(
    tmp_path: Path, sample_manifest_data: dict[str, object]
) -> None:
    output = report([receipt(0, "job-1"), receipt(1, "job-2")], [made(0), made(1)])

    done, _ = settle(tmp_path, sample_manifest_data, output)

    assert done.outcome == "failed"
    assert done.detail is not None and "no output failed" in done.detail
