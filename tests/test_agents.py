from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from clo.models.agents import (
    ExperimentPlan,
    FailureAnalysis,
    PatchResult,
)
from clo.models.evaluation import EvaluationResult
from clo.models.manifest import Manifest
from clo.models.policy import Policy
from clo.workflow.executors import (
    experiment_planner_executor,
    failure_analyst_executor,
    memory_summarizer_executor,
    patch_proposer_executor,
)
from clo.workflow.messages import (
    AnalysisResult,
    EvalOutput,
    IterationInput,
    IterationOutput,
    PatchOutput,
    PlanResult,
    store_iteration_context,
)


@dataclass
class MockContext:
    messages: list[Any] = field(default_factory=list)
    outputs: list[Any] = field(default_factory=list)
    _state: dict[str, Any] = field(default_factory=dict)

    async def send_message(self, msg: Any) -> None:
        self.messages.append(msg)

    async def yield_output(self, output: Any) -> None:
        self.outputs.append(output)

    def set_state(self, key: str, value: Any) -> None:
        self._state[key] = value

    def get_state(self, key: str) -> Any:
        return self._state[key]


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


def _make_iteration_input(tmp_path: Path) -> IterationInput:
    manifest = _make_manifest(tmp_path)
    return IterationInput(
        repo_path=tmp_path,
        worktree_path=tmp_path,
        manifest=manifest,
        policy=Policy(objective={"primary_metric": "f1", "direction": "maximize"}),
        adapter=object(),
        baseline_eval=EvaluationResult(
            aggregate_metrics={"f1": 0.85, "latency": 200.0}, passed=True
        ),
        run_id="run-test",
        experiment_id="exp-001",
        baseline_ref="abc123",
    )


class TestFailureAnalystExecutor:
    def test_produces_analysis(self, tmp_path: Path) -> None:
        msg = _make_iteration_input(tmp_path)
        ctx = MockContext()
        asyncio.run(failure_analyst_executor._original_func(msg, ctx))
        assert len(ctx.messages) == 1
        result = ctx.messages[0]
        assert isinstance(result, AnalysisResult)
        assert isinstance(result.failure_analysis, FailureAnalysis)
        assert len(result.failure_analysis.root_causes) > 0


class TestExperimentPlannerExecutor:
    def test_produces_plan(self, tmp_path: Path) -> None:
        analysis = FailureAnalysis(
            root_causes=["test"],
            failure_modes=[],
            metric_analysis="test",
            recommendations=["test"],
        )
        msg = AnalysisResult(failure_analysis=analysis)
        ctx = MockContext()
        asyncio.run(experiment_planner_executor._original_func(msg, ctx))
        assert len(ctx.messages) == 1
        result = ctx.messages[0]
        assert isinstance(result, PlanResult)
        assert result.experiment_plan.hypothesis != ""


class TestPatchProposerExecutor:
    def test_writes_files_and_produces_result(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        plan = ExperimentPlan(
            hypothesis="Improve prompt",
            target_surfaces=["prompt.main"],
            change_strategy="Add instructions",
            expected_impact="+0.03 f1",
        )
        msg = PlanResult(experiment_plan=plan)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        asyncio.run(patch_proposer_executor._original_func(msg, ctx))
        assert len(ctx.messages) == 1
        result = ctx.messages[0]
        assert isinstance(result, PatchOutput)
        assert result.patch_result is not None
        assert "plugin/prompts/main.md" in result.patch_result.files_written
        assert (tmp_path / "plugin" / "prompts" / "main.md").exists()

    def test_stop_recommendation_skips_patch(self, tmp_path: Path) -> None:
        plan = ExperimentPlan(
            hypothesis="test",
            target_surfaces=[],
            change_strategy="",
            expected_impact="",
            stop_recommendation=True,
            stop_reason="Enough experiments",
        )
        msg = PlanResult(experiment_plan=plan, stop_recommendation=True)
        ctx = MockContext()
        asyncio.run(patch_proposer_executor._original_func(msg, ctx))
        result = ctx.messages[0]
        assert isinstance(result, PatchOutput)
        assert result.validation_failure == ["stop_recommended"]


class TestMemorySummarizerExecutor:
    def test_passed_produces_lesson(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        patch_result = PatchResult(
            files_written=["prompt.md"],
            change_description="Improved prompt",
        )
        eval_result = EvaluationResult(
            aggregate_metrics={"f1": 0.90, "latency": 200.0}, passed=True
        )
        msg = EvalOutput(
            evaluation_result=eval_result,
            patch_result=patch_result,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        asyncio.run(memory_summarizer_executor._original_func(msg, ctx))
        assert len(ctx.outputs) == 1
        output = ctx.outputs[0]
        assert isinstance(output, IterationOutput)
        assert output.experiment_record is not None
        assert output.experiment_record.passed is True
        assert output.memory_update is not None
        assert len(output.memory_update.lessons) > 0

    def test_failed_produces_failed_direction(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        patch_result = PatchResult(
            files_written=["prompt.md"],
            change_description="Bad change",
        )
        eval_result = EvaluationResult(
            aggregate_metrics={"f1": 0.70, "latency": 200.0}, passed=True
        )
        msg = EvalOutput(
            evaluation_result=eval_result,
            patch_result=patch_result,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        asyncio.run(memory_summarizer_executor._original_func(msg, ctx))
        output = ctx.outputs[0]
        assert isinstance(output, IterationOutput)
        assert output.experiment_record is not None
        assert output.experiment_record.passed is False
        assert output.memory_update is not None
        assert len(output.memory_update.failed_directions) > 0

    def test_no_patch_recommends_stop(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        msg = EvalOutput(patch_result=None)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        asyncio.run(memory_summarizer_executor._original_func(msg, ctx))
        output = ctx.outputs[0]
        assert isinstance(output, IterationOutput)
        assert output.stop_recommendation is True
