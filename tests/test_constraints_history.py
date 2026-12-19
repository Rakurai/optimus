"""Constraints decide eligibility before score, read from the commit record (R2 to R7).

Every record is parsed from a hand-written commit message in the specified trailer format, so the
expected statuses and scores are written here and do not pass through the commit writer.
"""

from __future__ import annotations

import pytest

from clo.core.experiment_history import (
    RawCommit,
    derive_best_experiment,
    derive_experiment_log,
    derive_stall_count,
    parse_commit_message,
)
from clo.core.stop_check import check_stop
from clo.models.experiment import CompletionReason, ExperimentRecord
from clo.models.policy import ObjectiveConfig, Policy, StopConditions
from tests.constraint_support import commit_message

PASSED = {"quality": "passed"}
FAILED = {"quality": "failed"}
UNVERIFIED = {"quality": "unverified"}


def _policy(
    target_score: float | None = None, no_improvement_after: int | None = None
) -> Policy:
    return Policy(
        objective=ObjectiveConfig(primary_metric="score"),
        stop_conditions=StopConditions(
            target_score=target_score, no_improvement_after=no_improvement_after
        ),
    )


def _log(*messages: str) -> list[ExperimentRecord]:
    return derive_experiment_log([RawCommit(sha=f"sha{i}", message=m) for i, m in enumerate(messages)])


class TestTheRecordCarriesConstraintsAndEvidence:
    """R7."""

    def test_each_constraint_trailer_and_the_evidence_trailer_are_read_back(self) -> None:
        message = commit_message(
            "exp-001",
            after=0.7,
            constraints={"quality": "failed", "latency": "passed", "audit": "unverified"},
            evidence="run-17",
        )

        record = parse_commit_message(message)

        assert record is not None
        assert record.constraints == {
            "quality": "failed",
            "latency": "passed",
            "audit": "unverified",
        }
        assert record.evidence_ref == "run-17"

    def test_a_record_without_the_trailers_has_no_constraints_and_no_evidence(self) -> None:
        record = parse_commit_message(commit_message("exp-001", after=0.7))

        assert record is not None
        assert record.constraints == {}
        assert record.evidence_ref is None


class TestBestIsChosenAmongFeasibleExperiments:
    """R2, R5."""

    def test_a_feasible_lower_score_beats_an_infeasible_higher_one(self) -> None:
        history = _log(
            commit_message("exp-001", after=0.9, constraints=FAILED),
            commit_message("exp-002", after=0.6, constraints=PASSED),
        )

        best = derive_best_experiment(history, _policy())

        assert best is not None
        assert best.experiment_id == "exp-002"

    @pytest.mark.parametrize("status", ["failed", "unverified"])
    def test_an_experiment_that_is_not_fully_passed_is_never_best(self, status: str) -> None:
        history = _log(commit_message("exp-001", after=0.9, constraints={"quality": status}))

        assert derive_best_experiment(history, _policy()) is None

    def test_one_failed_constraint_among_passed_ones_makes_the_result_infeasible(self) -> None:
        history = _log(
            commit_message(
                "exp-001", after=0.9, constraints={"a": "passed", "b": "failed", "c": "passed"}
            )
        )

        assert derive_best_experiment(history, _policy()) is None

    def test_a_result_with_no_constraints_is_feasible(self) -> None:
        history = _log(commit_message("exp-001", after=0.6))

        best = derive_best_experiment(history, _policy())

        assert best is not None
        assert best.experiment_id == "exp-001"

    def test_between_feasible_results_the_higher_score_wins(self) -> None:
        history = _log(
            commit_message("exp-001", after=0.6, constraints=PASSED),
            commit_message("exp-002", after=0.7, constraints=PASSED),
            commit_message("exp-003", after=0.65, constraints=PASSED),
        )

        best = derive_best_experiment(history, _policy())

        assert best is not None
        assert best.experiment_id == "exp-002"


class TestStopConditionsCountOnlyFeasibleResults:
    """R6."""

    def test_an_infeasible_result_over_the_target_does_not_stop_the_run(self) -> None:
        policy = _policy(target_score=0.85)
        history = _log(commit_message("exp-001", after=0.9, constraints=FAILED))
        best = derive_best_experiment(history, policy)

        assert check_stop(history, policy, best) is None

    def test_a_feasible_result_over_the_target_stops_the_run(self) -> None:
        policy = _policy(target_score=0.85)
        history = _log(commit_message("exp-001", after=0.9, constraints=PASSED))
        best = derive_best_experiment(history, policy)

        assert check_stop(history, policy, best) is (
            CompletionReason.converged
        )

    def test_an_infeasible_improvement_does_not_reset_the_stall_count(self) -> None:
        history = _log(
            commit_message("exp-001", after=0.6, constraints=PASSED),
            commit_message("exp-002", after=0.9, constraints=FAILED),
            commit_message("exp-003", after=0.95, constraints=UNVERIFIED),
        )

        assert derive_stall_count(history, _policy()) == 2

    def test_no_improvement_after_stops_a_run_whose_only_gains_are_infeasible(self) -> None:
        policy = _policy(no_improvement_after=2)
        history = _log(
            commit_message("exp-001", after=0.6, constraints=PASSED),
            commit_message("exp-002", after=0.9, constraints=FAILED),
            commit_message("exp-003", after=0.95, constraints=FAILED),
        )
        best = derive_best_experiment(history, policy)

        assert check_stop(history, policy, best) is (
            CompletionReason.converged
        )
