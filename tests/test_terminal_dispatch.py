"""Record construction from an iteration's terminal (pure: no git, no conversation)."""

from __future__ import annotations

from clo.core.run_loop import build_record
from clo.core.iteration import AbandonSignal, SuccessEvalOutput
from clo.models.evaluation import EvaluationResult


def _record(terminal: SuccessEvalOutput | AbandonSignal):  # type: ignore[no-untyped-def]
    return build_record(
        terminal,
        run_id="run-1",
        experiment_id="exp-001",
        primary_metric="f1",
    )


def test_success_record_carries_the_measured_result() -> None:
    record = _record(
        SuccessEvalOutput(
            hypothesis="Add structure",
            lesson="L",
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.92}),
            surface_tree="tree",
            attempt_id="attempt-001",
        )
    )

    assert (record.outcome, record.hypothesis, record.lesson) == ("measured", "Add structure", "L")
    assert record.primary_after == 0.92
    assert record.metrics_after == {"f1": 0.92}


def test_a_result_without_a_usable_primary_is_unscored() -> None:
    record = _record(
        SuccessEvalOutput(
            hypothesis="Add structure",
            lesson="",
            evaluation_result=EvaluationResult(aggregate_metrics={"g": 1.0}),
            surface_tree="tree",
            attempt_id="attempt-001",
            scored=False,
        )
    )

    assert (record.outcome, record.primary_after) == ("unscored", None)
    assert record.metrics_after == {"g": 1.0}
    assert not record.eligible


def test_abandoned_record_carries_reason_stage_and_attempts() -> None:
    record = _record(AbandonSignal("check_burnout", attempts=3))

    assert record.outcome == "abandoned"
    assert (record.abandon_reason, record.abandon_stage, record.abandon_attempts) == (
        "check_burnout",
        "check",
        3,
    )
    assert record.primary_after is None
