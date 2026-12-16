"""Pure-function tests for the terminal-dispatch helper (ADR-0010).

The workflow yields one of three typed terminal messages
(``SuccessEvalOutput | FailureEvalOutput | AbandonSignal``) and the run
loop calls :func:`build_record` to convert each into an
:class:`ExperimentRecord`. These tests exercise the dispatch table
directly — no workflow, no git, no LLM — so the record-construction
contract is locked in independent of the run-loop's commit plumbing.
"""

from __future__ import annotations

import pytest

from clo.core.abandon_envelope import release_envelope
from clo.core.run_loop import build_record
from clo.messages import AbandonSignal, FailureEvalOutput, SuccessEvalOutput
from clo.models.abandon_envelope import RoleMalformedPayload
from clo.models.agents import (
    ExperimentPlan,
    FailureAnalysis,
    ProposerResult,
    SuccessAnalysis,
)
from clo.models.evaluation import EvaluationResult, RunnerOutput


def _plan() -> ExperimentPlan:
    return ExperimentPlan(
        hypothesis="Add structure",
        change_strategy="Append directives",
        expected_impact="+0.03 f1",
    )


class TestSuccessTerminal:
    def test_record_carries_success_outcome_and_metrics(self) -> None:
        terminal = SuccessEvalOutput(
            success_analysis=SuccessAnalysis(lesson="L", success_summary="S"),
            proposer_result=ProposerResult(rationale="r"),
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.92}),
            plan=_plan(),
        )

        record = build_record(
            terminal,
            run_id="run-1",
            experiment_id="exp-001",
            primary_metric="f1",
            primary_before=0.85,
            baseline_metrics={"f1": 0.85},
        )

        assert record.outcome == "success"
        assert record.hypothesis == "Add structure"
        assert record.change_description == "r"
        assert record.lesson == "L"
        assert record.primary_metric == "f1"
        assert record.primary_before == 0.85
        assert record.primary_after == 0.92
        assert record.metrics_before == {"f1": 0.85}
        assert record.metrics_after == {"f1": 0.92}
        assert not record.abandon_reason
        assert record.abandon_envelope is None


class TestFailureTerminal:
    def test_record_carries_revise_outcome_with_empty_metrics(self) -> None:
        terminal = FailureEvalOutput(
            failure_analysis=FailureAnalysis(
                diagnosis="bad approach",
                repair_target="revise",
                revise_direction="try X instead",
            ),
            proposer_result=ProposerResult(rationale="r"),
            runner_output=RunnerOutput(exit_code=1),
            plan=_plan(),
        )

        record = build_record(
            terminal,
            run_id="run-1",
            experiment_id="exp-002",
            primary_metric="f1",
            primary_before=0.85,
            baseline_metrics={"f1": 0.85},
        )

        assert record.outcome == "revise"
        assert record.hypothesis == "Add structure"
        assert record.change_description == "r"
        assert record.lesson == ""
        assert record.primary_after is None
        assert record.metrics_after == {}


class TestAbandonTerminal:
    def test_record_carries_envelope_and_blank_hypothesis(self) -> None:
        envelope = RoleMalformedPayload(
            reason="proposer_malformed",
            role="patch_proposer",
            retry_count=2,
            llm_prose="",
        )
        terminal = AbandonSignal(envelope=envelope, plan=_plan())

        record = build_record(
            terminal,
            run_id="run-1",
            experiment_id="exp-003",
            primary_metric="f1",
            primary_before=0.85,
            baseline_metrics={"f1": 0.85},
        )

        assert record.outcome == "abandoned"
        assert record.hypothesis == ""
        assert record.change_description == ""
        assert record.abandon_reason == "proposer_malformed"
        assert record.abandon_envelope == release_envelope(envelope)
        assert record.abandon_stage == "propose"


class TestErrorPaths:
    def test_success_terminal_without_proposer_result_raises(self) -> None:
        terminal = SuccessEvalOutput(
            success_analysis=SuccessAnalysis(lesson="L", success_summary="S"),
            proposer_result=None,
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.92}),
            plan=_plan(),
        )
        with pytest.raises(ValueError, match="proposer result"):
            build_record(
                terminal,
                run_id="run-1",
                experiment_id="exp-001",
                primary_metric="f1",
                primary_before=0.85,
                baseline_metrics={"f1": 0.85},
            )
