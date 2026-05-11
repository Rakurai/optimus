from __future__ import annotations

from pathlib import Path

import pytest

from clo.agents.failure_analyst import mock_analyze_failure
from clo.agents.experiment_planner import mock_plan_experiment
from clo.agents.patch_proposer import mock_propose_patch
from clo.agents.sanity_repair import mock_repair_validation
from clo.agents.memory_summarizer import mock_summarize_experiment
from clo.models.agents import (
    ExperimentPlan,
    FailureAnalysis,
    MemoryUpdate,
    PatchResult,
    SanityRepairResult,
)
from clo.models.evaluation import EvaluationResult, ValidationError
from clo.models.experiment import ExperimentDecision, ExperimentRecord
from clo.models.manifest import Manifest


def _make_manifest(tmp_path: Path) -> Manifest:
    prompt_path = tmp_path / "plugin" / "prompts" / "main.md"
    prompt_path.parent.mkdir(parents=True, exist_ok=True)
    prompt_path.write_text("Original prompt content")

    return Manifest(
        id="test",
        name="Test",
        runtime={"type": "cli", "entrypoint": "python plugin/run.py"},
        evaluation={"evaluator": "clo/evaluator.py"},
        surface=[
            {"id": "prompt.main", "kind": "prompt", "path": "plugin/prompts/main.md"},
        ],
    )


def _make_evaluation(passed: bool = True) -> EvaluationResult:
    return EvaluationResult(
        aggregate_metrics={"f1": 0.85, "latency": 200.0},
        passed=passed,
    )


def _make_experiment(decision: ExperimentDecision = ExperimentDecision.promoted) -> ExperimentRecord:
    return ExperimentRecord(
        run_id="run-test",
        experiment_id="exp-001",
        decision=decision,
        hypothesis="Test hypothesis",
        change_description="Test change",
        primary_metric="f1",
        primary_before=0.80,
        primary_after=0.85 if decision == ExperimentDecision.promoted else 0.75,
        lesson="Test lesson",
    )


class TestMockFailureAnalyst:
    def test_returns_valid_type(self) -> None:
        result = mock_analyze_failure(
            evaluation=_make_evaluation(passed=False),
            baseline=_make_evaluation(),
        )
        assert isinstance(result.result, FailureAnalysis)
        assert len(result.result.root_causes) > 0
        assert len(result.result.recommendations) > 0


class TestMockExperimentPlanner:
    def test_returns_valid_type(self) -> None:
        result = mock_plan_experiment()
        assert isinstance(result.result, ExperimentPlan)
        assert result.result.hypothesis != ""
        assert len(result.result.target_surfaces) > 0
        assert result.result.stop_recommendation is False


class TestMockPatchProposer:
    def test_writes_files_and_returns_result(self, tmp_path: Path) -> None:
        manifest = _make_manifest(tmp_path)
        plan = ExperimentPlan(
            hypothesis="Improve prompt",
            target_surfaces=["prompt.main"],
            change_strategy="Add instructions",
            expected_impact="+0.03 f1",
        )
        result = mock_propose_patch(plan, tmp_path, manifest)
        assert isinstance(result.result, PatchResult)
        assert "plugin/prompts/main.md" in result.result.files_written
        assert (tmp_path / "plugin" / "prompts" / "main.md").exists()


class TestMockSanityRepair:
    def test_returns_valid_type(self, tmp_path: Path) -> None:
        errors = [
            ValidationError(path="test.json", message="Invalid JSON", category="syntax"),
        ]
        result = mock_repair_validation(errors, tmp_path)
        assert isinstance(result.result, SanityRepairResult)
        assert result.result.confident is False


class TestMockMemorySummarizer:
    def test_promoted_produces_lesson(self) -> None:
        experiment = _make_experiment(ExperimentDecision.promoted)
        result = mock_summarize_experiment(experiment)
        assert isinstance(result.result, MemoryUpdate)
        assert len(result.result.lessons) > 0

    def test_failed_produces_failed_direction(self) -> None:
        experiment = _make_experiment(ExperimentDecision.failed)
        result = mock_summarize_experiment(experiment)
        assert isinstance(result.result, MemoryUpdate)
        assert len(result.result.failed_directions) > 0
