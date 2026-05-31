"""Test workflow executors via _original_func with mocked LLM client (ADR-0003).

Tests mock at the LLM boundary — patching clo.llm.get_openai_client — so that
executors exercise the real code path (skill construction, agent creation, prompt
building) with a mock client that returns canned structured responses.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import BaseModel

from clo.adapters.base import AgentRole, ProposerCheckObjection
from clo.adapters.generic import GenericPlatformAdapter
from clo.agents.context import CompositeContextProvider, IterationContextProvider
from clo.models.agents import (
    ExperimentPlan,
    FailureAnalysis,
    ProposerResult,
    SuccessAnalysis,
)
from clo.models.evaluation import EvaluationResult, RunnerOutput
from clo.models.manifest import Manifest
from clo.models.policy import Policy
from clo.workflow.executors import (
    experiment_planner_executor,
    failure_evaluator_executor,
    memory_summarizer_executor,
    patch_proposer_executor,
    success_evaluator_executor,
    validator_executor,
)
from clo.messages import (
    AbandonSignal,
    EvalOutput,
    FailureEvalOutput,
    IterationInput,
    IterationOutput,
    PatchOutput,
    PlanResult,
    RouterOutput,
    SuccessEvalOutput,
    ValidatorOutput,
    ValidatorReport,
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
        return self._state.get(key)


def _mock_agent_for(value: BaseModel) -> MagicMock:
    """Build a mock OpenAIChatCompletionClient whose .as_agent().run() returns value."""
    mock_response = MagicMock()
    mock_response.value = value

    mock_agent = MagicMock()
    mock_agent.run = AsyncMock(return_value=mock_response)

    mock_client = MagicMock()
    mock_client.as_agent.return_value = mock_agent

    return mock_client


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
        adapter=GenericPlatformAdapter(),
        baseline_eval=EvaluationResult(
            aggregate_metrics={"f1": 0.85, "latency": 200.0},
        ),
        run_id="run-test",
        experiment_id="exp-001",
        baseline_ref="abc123",
    )


class TestExperimentPlannerExecutor:
    def test_produces_plan(self, tmp_path: Path) -> None:
        msg = _make_iteration_input(tmp_path)
        ctx = MockContext()

        canned = ExperimentPlan(
            hypothesis="Add table structure instructions to prompt",
            target_surfaces=["prompt.main"],
            change_strategy="Add row/column preservation directives",
            expected_impact="field_f1 +0.03",
        )
        mock_client = _mock_agent_for(canned)

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(experiment_planner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert len(ctx.messages) == 1
        result = ctx.messages[0]
        assert isinstance(result, PlanResult)
        assert result.experiment_plan.hypothesis == "Add table structure instructions to prompt"
        assert result.stop_recommendation is False

        mock_client.as_agent.assert_called_once()
        mock_client.as_agent.return_value.run.assert_called_once()

    def test_stop_recommendation(self, tmp_path: Path) -> None:
        msg = _make_iteration_input(tmp_path)
        ctx = MockContext()

        canned = ExperimentPlan(
            hypothesis="No further improvement possible",
            stop_recommendation=True,
            stop_reason="Metrics have converged",
        )
        mock_client = _mock_agent_for(canned)

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(experiment_planner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, PlanResult)
        assert result.stop_recommendation is True
        assert result.stop_reason == "Metrics have converged"

    def test_handles_none_response(self, tmp_path: Path) -> None:
        msg = _make_iteration_input(tmp_path)
        ctx = MockContext()
        mock_client = _mock_agent_for(ExperimentPlan(hypothesis="dummy"))
        mock_client.as_agent.return_value.run = AsyncMock(return_value=MagicMock(value=None))

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(experiment_planner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, PlanResult)
        assert result.stop_recommendation is True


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
        ctx.set_state("repair_attempts", 0)

        canned = ProposerResult(
            rationale="Added table extraction instructions",
        )

        mock_response = MagicMock()
        mock_response.value = canned

        mock_agent = MagicMock()

        async def mock_run(*args: Any, **kwargs: Any) -> Any:
            (tmp_path / "plugin" / "prompts" / "main.md").write_text(
                "# Improved prompt\nExtract tables with structure.\n"
            )
            return mock_response

        mock_agent.run = mock_run
        mock_client = MagicMock()
        mock_client.as_agent.return_value = mock_agent

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert len(ctx.messages) == 1
        result = ctx.messages[0]
        assert isinstance(result, PatchOutput)
        assert result.proposer_result is not None
        assert result.proposer_result.rationale == "Added table extraction instructions"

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

        asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, PatchOutput)
        assert result.validation_failure == ["stop_recommended"]

    def test_none_response_sends_validation_failure(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        plan = ExperimentPlan(
            hypothesis="Improve prompt",
            target_surfaces=["prompt.main"],
            change_strategy="test",
            expected_impact="test",
        )
        msg = PlanResult(experiment_plan=plan)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)

        mock_client = _mock_agent_for(ProposerResult())
        mock_client.as_agent.return_value.run = AsyncMock(return_value=MagicMock(value=None))

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, PatchOutput)
        assert "agent_produced_no_output" in result.validation_failure


class TestSuccessEvaluatorExecutor:
    def test_produces_success_eval_output(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        proposer_result = ProposerResult(
            rationale="Improved prompt",
        )
        eval_result = EvaluationResult(aggregate_metrics={"f1": 0.92})
        msg = EvalOutput(evaluation_result=eval_result, proposer_result=proposer_result)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)

        canned = SuccessAnalysis(
            lesson="Adding structure worked well.",
            success_summary="f1 improved from 0.85 to 0.92.",
        )
        mock_client = _mock_agent_for(canned)

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(success_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert len(ctx.messages) == 1
        result = ctx.messages[0]
        assert isinstance(result, SuccessEvalOutput)
        assert result.success_analysis.lesson == "Adding structure worked well."
        assert result.proposer_result is proposer_result

    def test_handles_none_response(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        msg = EvalOutput(
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
            proposer_result=ProposerResult(rationale="x"),
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)

        mock_client = _mock_agent_for(SuccessAnalysis(lesson="x", success_summary="y"))
        mock_client.as_agent.return_value.run = AsyncMock(return_value=MagicMock(value=None))

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(success_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, SuccessEvalOutput)
        assert result.success_analysis.lesson == "Approach worked."


class TestFailureEvaluatorExecutor:
    def test_repair_target_loops_back_to_proposer(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        proposer_result = ProposerResult(rationale="Bad impl")
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=1, stderr="crash"),
            proposer_result=proposer_result,
            comparable=False,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)
        ctx.set_state("repair_history", [])
        ctx.set_state(
            "experiment_plan",
            ExperimentPlan(hypothesis="Improve prompt", change_strategy="Add instructions"),
        )

        canned = FailureAnalysis(
            diagnosis="Wrong regex pattern",
            repair_target="repair",
            repair_direction="Use r'\\d+' instead of '\\d+'",
        )
        mock_client = _mock_agent_for(canned)

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(failure_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert len(ctx.messages) == 1
        result = ctx.messages[0]
        # Repair path returns PlanResult to loop back to patch_proposer
        assert isinstance(result, PlanResult)
        assert ctx.get_state("repair_attempts") == 1

    def test_revise_target_sends_failure_eval_output(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        proposer_result = ProposerResult(rationale="Wrong hypothesis")
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=1, stderr="wrong approach"),
            proposer_result=proposer_result,
            comparable=False,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)
        ctx.set_state("repair_history", [])
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="Bad idea"))

        canned = FailureAnalysis(
            diagnosis="Hypothesis was wrong",
            repair_target="revise",
            revise_direction="Try a completely different approach",
        )
        mock_client = _mock_agent_for(canned)

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(failure_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, FailureEvalOutput)
        assert result.failure_analysis.repair_target == "revise"

    def test_repair_burnout_emits_abandon_signal(self, tmp_path: Path) -> None:
        """When repair_attempts >= cap, abandon iteration with repair-burnout."""
        inp = _make_iteration_input(tmp_path)
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=1),
            proposer_result=ProposerResult(rationale="repeated fail"),
            comparable=False,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 3)  # at the cap (default 3)
        ctx.set_state("repair_history", ["attempt1", "attempt2", "attempt3"])
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="test"))

        canned = FailureAnalysis(
            diagnosis="Still failing",
            repair_target="repair",
            repair_direction="Try again",
        )
        mock_client = _mock_agent_for(canned)

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(failure_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        # Burnout → AbandonSignal, not repair loop or commit.
        assert isinstance(result, AbandonSignal)
        assert result.reason == "repair-burnout"

    def test_handles_none_response_as_revise(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=1),
            proposer_result=ProposerResult(rationale="x"),
            comparable=False,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)
        ctx.set_state("repair_history", [])
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))

        mock_client = _mock_agent_for(
            FailureAnalysis(diagnosis="x", repair_target="repair", repair_direction="y")
        )
        mock_client.as_agent.return_value.run = AsyncMock(return_value=MagicMock(value=None))

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(failure_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, AbandonSignal)
        assert result.reason == "analyst-malformed"


class TestMemorySummarizerExecutor:
    def test_success_eval_produces_lesson(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        proposer_result = ProposerResult(
            rationale="Improved prompt",
        )
        eval_result = EvaluationResult(aggregate_metrics={"f1": 0.90, "latency": 200.0})
        msg = SuccessEvalOutput(
            success_analysis=SuccessAnalysis(
                lesson="Structure helps.",
                success_summary="Went from 0.85 to 0.90.",
            ),
            proposer_result=proposer_result,
            evaluation_result=eval_result,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)

        asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert len(ctx.outputs) == 1
        output = ctx.outputs[0]
        assert isinstance(output, IterationOutput)
        assert output.experiment_record is not None
        assert output.experiment_record.outcome == "success"
        assert output.memory_update is not None
        assert len(output.memory_update.lessons) > 0

    def test_failure_eval_produces_failed_direction(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        proposer_result = ProposerResult(
            rationale="Bad change",
        )
        msg = FailureEvalOutput(
            failure_analysis=FailureAnalysis(
                diagnosis="Wrong approach",
                repair_target="revise",
                revise_direction="Try something different",
            ),
            proposer_result=proposer_result,
            runner_output=RunnerOutput(exit_code=1),
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)

        asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        output = ctx.outputs[0]
        assert isinstance(output, IterationOutput)
        assert output.experiment_record is not None
        assert output.experiment_record.outcome == "revise"
        assert output.memory_update is not None
        assert len(output.memory_update.failed_directions) > 0

    def test_no_patch_recommends_stop(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        msg = SuccessEvalOutput(
            success_analysis=SuccessAnalysis(lesson="x", success_summary="y"),
            proposer_result=None,
            evaluation_result=EvaluationResult(aggregate_metrics={}),
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)

        asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        output = ctx.outputs[0]
        assert isinstance(output, IterationOutput)
        assert output.stop_recommendation is True

    def test_abandon_signal_emits_abandoned_iteration_output(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        msg = AbandonSignal(reason="proposer_check_burnout", diagnosis="surface violation")
        ctx = MockContext()
        store_iteration_context(ctx, inp)

        asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        output = ctx.outputs[0]
        assert isinstance(output, IterationOutput)
        assert output.kind == "abandoned"
        assert output.abandon_reason == "proposer_check_burnout"
        assert output.failure_diagnosis == "surface violation"
        assert output.experiment_record is None

    def test_abandoned_outcome_produces_failed_direction_with_marker(self, tmp_path: Path) -> None:
        """Abandoned iterations write to failed_directions.md with the [abandoned: <reason>] marker."""
        inp = _make_iteration_input(tmp_path)
        msg = AbandonSignal(reason="repair-burnout", diagnosis="three repairs all failed")
        ctx = MockContext()
        store_iteration_context(ctx, inp)

        asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        output = ctx.outputs[0]
        assert output.kind == "abandoned"
        assert output.memory_update is not None
        assert len(output.memory_update.failed_directions) >= 1
        # Marker is the discriminator the planner reads to spot abandon patterns.
        assert any(
            d.title.startswith("[abandoned: repair-burnout]")
            for d in output.memory_update.failed_directions
        )

    def test_summarizer_agent_invoked_when_llm_available(self, tmp_path: Path) -> None:
        """When the LLM agent returns a MemoryUpdate, the executor uses it."""
        inp = _make_iteration_input(tmp_path)
        msg = SuccessEvalOutput(
            success_analysis=SuccessAnalysis(lesson="x", success_summary="y"),
            proposer_result=ProposerResult(rationale="ok"),
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)

        from clo.models.agents import Lesson, MemoryUpdate

        canned = MemoryUpdate(lessons=[Lesson(title="LLM-derived", body="agent wrote this")])
        mock_client = _mock_agent_for(canned)

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        output = ctx.outputs[0]
        assert output.memory_update is not None
        assert output.memory_update.lessons[0].title == "LLM-derived"
        # Verify the agent was constructed (i.e. the role-specific provider was wired).
        mock_client.as_agent.assert_called_once()

    def test_repair_attempts_recorded_on_record(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        proposer_result = ProposerResult(rationale="Fixed after repair")
        eval_result = EvaluationResult(aggregate_metrics={"f1": 0.88})
        msg = SuccessEvalOutput(
            success_analysis=SuccessAnalysis(lesson="took 2 repairs", success_summary="done"),
            proposer_result=proposer_result,
            evaluation_result=eval_result,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 2)

        asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        output = ctx.outputs[0]
        assert output.experiment_record is not None
        assert output.experiment_record.repair_attempts == 2


class TestCompositeContextProvider:
    def test_delegates_to_all_providers(self) -> None:
        calls: list[str] = []

        class TrackingProvider(IterationContextProvider):
            def __init__(self, label: str) -> None:
                super().__init__(label)
                self._label = label

            async def before_run(self, **kwargs: Any) -> None:
                calls.append(self._label)
                await super().before_run(**kwargs)

        p1 = TrackingProvider("first")
        p2 = TrackingProvider("second")
        composite = CompositeContextProvider([p1, p2])

        session_ctx = MagicMock()
        session_ctx.instructions = []
        asyncio.run(
            composite.before_run(
                agent=MagicMock(),
                session=MagicMock(),
                context=session_ctx,
                state={},
            )
        )

        assert calls == ["first", "second"]

    def test_empty_providers_is_noop(self) -> None:
        composite = CompositeContextProvider([])
        session_ctx = MagicMock()
        asyncio.run(
            composite.before_run(
                agent=MagicMock(),
                session=MagicMock(),
                context=session_ctx,
                state={},
            )
        )


class TestPatchProposerAddendum:
    def test_addendum_reaches_system_prompt(self, tmp_path: Path) -> None:
        """An adapter-injected addendum is appended to the base system prompt."""

        class CustomAdapter(GenericPlatformAdapter):
            def prompt_fragment(self, role: AgentRole) -> str:
                if role == "patch_proposer":
                    return "## Domain rule\nDo not modify schema keys."
                return ""

        inp = _make_iteration_input(tmp_path)
        inp = IterationInput(
            repo_path=inp.repo_path,
            worktree_path=inp.worktree_path,
            manifest=inp.manifest,
            policy=inp.policy,
            adapter=CustomAdapter(),
            baseline_eval=inp.baseline_eval,
            run_id=inp.run_id,
            experiment_id=inp.experiment_id,
            baseline_ref=inp.baseline_ref,
        )

        plan = ExperimentPlan(
            hypothesis="Improve prompt",
            target_surfaces=["prompt.main"],
            change_strategy="Add instructions",
            expected_impact="+0.03 f1",
        )
        msg = PlanResult(experiment_plan=plan)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)

        canned = ProposerResult(
            rationale="Done",
        )
        mock_response = MagicMock()
        mock_response.value = canned
        mock_agent = MagicMock()
        mock_agent.run = AsyncMock(return_value=mock_response)
        mock_client = MagicMock()
        mock_client.as_agent.return_value = mock_agent

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        call_kwargs = mock_client.as_agent.call_args.kwargs
        instructions = call_kwargs["instructions"]
        assert "## Domain rule" in instructions
        assert "Do not modify schema keys." in instructions


class TestValidatorExecutor:
    def test_no_patch_passes_through(self, tmp_path: Path) -> None:
        ctx = MockContext()
        store_iteration_context(ctx, _make_iteration_input(tmp_path))
        msg = PatchOutput(validation_failure=["stop_recommended"])

        asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, ValidatorOutput)
        assert result.blocked is False

    def test_mechanical_fail_loops_back_to_proposer(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))
        proposer_result = ProposerResult()
        msg = PatchOutput(proposer_result=proposer_result)

        # Mechanical pre-check: changed file outside surface should fail.
        with patch(
            "clo.workflow.executors.get_diff_stat",
            return_value=["plugin/forbidden.py"],
        ):
            asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        # Mechanical fail loops back via PlanResult, NOT a ValidatorOutput.
        assert isinstance(result, PlanResult)
        assert ctx.get_state("proposer_check_attempts") == 1

    def test_mechanical_fail_burnout_emits_validator_output(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))
        # Pre-set attempts to cap so next mechanical fail = burnout.
        ctx.set_state(
            "proposer_check_attempts", inp.policy.stop_conditions.proposer_check_retry_cap
        )
        proposer_result = ProposerResult()
        msg = PatchOutput(proposer_result=proposer_result)

        with patch(
            "clo.workflow.executors.get_diff_stat",
            return_value=["plugin/forbidden.py"],
        ):
            asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, ValidatorOutput)
        assert result.blocked is True
        assert result.burnout is True

    def test_adversarial_high_objection_loops_back(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))
        proposer_result = ProposerResult()
        msg = PatchOutput(proposer_result=proposer_result)

        canned = ValidatorReport(
            objections=[ProposerCheckObjection(severity="high", message="violates contract X")]
        )
        mock_client = _mock_agent_for(canned)

        with (
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
        ):
            asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, PlanResult)
        assert ctx.get_state("proposer_check_attempts") == 1

    def test_adversarial_medium_does_not_block(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))
        proposer_result = ProposerResult()
        msg = PatchOutput(proposer_result=proposer_result)

        canned = ValidatorReport(
            objections=[
                ProposerCheckObjection(severity="medium", message="style nit"),
                ProposerCheckObjection(severity="low", message="trivial"),
            ]
        )
        mock_client = _mock_agent_for(canned)

        with (
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
        ):
            asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, ValidatorOutput)
        assert result.blocked is False
        assert len(result.nonblocking_objections) == 2

    def test_adversarial_pass_emits_validator_output(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))
        proposer_result = ProposerResult()
        msg = PatchOutput(proposer_result=proposer_result)

        mock_client = _mock_agent_for(ValidatorReport(objections=[]))

        with (
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
        ):
            asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, ValidatorOutput)
        assert result.blocked is False
        assert result.nonblocking_objections == []
        assert result.proposer_result is proposer_result

    def test_high_objection_at_cap_emits_burnout(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))
        ctx.set_state(
            "proposer_check_attempts", inp.policy.stop_conditions.proposer_check_retry_cap
        )
        proposer_result = ProposerResult()
        msg = PatchOutput(proposer_result=proposer_result)

        canned = ValidatorReport(
            objections=[ProposerCheckObjection(severity="high", message="still violates contract")]
        )
        mock_client = _mock_agent_for(canned)

        with (
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
        ):
            asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, ValidatorOutput)
        assert result.burnout is True

    def test_validator_reads_diff_independently_of_rationale(self, tmp_path: Path) -> None:
        """Regression guard for ADR-0007: the adversarial validator's surface-
        compliance reasoning is driven by the diff (via the `diff-reader` skill),
        not by `ProposerResult.rationale`. The proposer can lie or be silent;
        objection text must still ground in concrete diff content.
        """
        from clo.core.git_ops import add_and_commit, get_head_sha, init_repo

        init_repo(tmp_path)
        (tmp_path / "plugin" / "prompts").mkdir(parents=True)
        (tmp_path / "plugin" / "prompts" / "main.md").write_text("Original prompt content")
        add_and_commit("baseline", cwd=tmp_path)
        baseline_ref = get_head_sha(cwd=tmp_path)

        # Proposer edit: real change on disk; rationale deliberately omits any
        # mention of what changed, so an objection grounded in the diff cannot
        # be plagiarising the rationale.
        (tmp_path / "plugin" / "prompts" / "main.md").write_text(
            "Original prompt content\n<FORBIDDEN_TOKEN>"
        )

        manifest = _make_manifest(tmp_path)
        # Re-write the surface file to match the edited path
        (tmp_path / "plugin" / "prompts" / "main.md").write_text(
            "Original prompt content\n<FORBIDDEN_TOKEN>"
        )

        inp = IterationInput(
            repo_path=tmp_path,
            worktree_path=tmp_path,
            manifest=manifest,
            policy=Policy(objective={"primary_metric": "f1", "direction": "maximize"}),
            adapter=GenericPlatformAdapter(),
            baseline_eval=EvaluationResult(aggregate_metrics={"f1": 0.85}),
            run_id="run-test",
            experiment_id="exp-001",
            baseline_ref=baseline_ref,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))

        rationale_text = "made a small refinement"
        proposer_result = ProposerResult(rationale=rationale_text)
        msg = PatchOutput(proposer_result=proposer_result)

        # Canned objection grounded in the actual diff (the FORBIDDEN_TOKEN line),
        # with zero overlap with rationale_text.
        objection_text = "diff introduces <FORBIDDEN_TOKEN> in plugin/prompts/main.md"
        canned = ValidatorReport(
            objections=[ProposerCheckObjection(severity="high", message=objection_text)]
        )
        mock_client = _mock_agent_for(canned)

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        # Validator agent was constructed with a `diff-reader` skill — the
        # affordance that lets it read the diff independently of ProposerResult.
        ctx_providers = mock_client.as_agent.call_args.kwargs["context_providers"]
        skill_names: set[str] = set()
        for provider in ctx_providers:
            skills = getattr(provider, "_skills", None)
            if isinstance(skills, dict):
                skill_names.update(skills.keys())
            elif skills:
                for skill in skills:
                    skill_names.add(getattr(skill, "name", ""))
        assert "diff-reader" in skill_names

        # Objection content is grounded in the diff and shares no token with
        # the proposer's rationale — the validator did not parrot the proposer.
        result = ctx.messages[0]
        assert isinstance(result, PlanResult)  # high → loop back to proposer
        directive = ctx.get_state("_validator_directive")
        assert "<FORBIDDEN_TOKEN>" in directive
        rationale_words = {w for w in rationale_text.split() if len(w) > 3}
        directive_words = set(directive.split())
        assert rationale_words.isdisjoint(directive_words)

    def test_uses_adapter_addendum_and_post_process(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)

        class _ScrubbingAdapter(GenericPlatformAdapter):
            def prompt_fragment(self, role: AgentRole) -> str:
                return (
                    "## Validator addendum\n\nReject any change to schema."
                    if role == "validator"
                    else ""
                )

            def post_process(
                self, role: AgentRole, _ctx: object, agent_output: BaseModel
            ) -> BaseModel:
                # Demonstrate the seam: scrub all messages to a fixed string.
                if role == "validator" and isinstance(agent_output, ValidatorOutput):
                    return ValidatorOutput(
                        proposer_result=agent_output.proposer_result,
                        blocked=agent_output.blocked,
                        block_reason="[scrubbed]" if agent_output.blocked else "",
                        nonblocking_objections=agent_output.nonblocking_objections,
                    )
                return agent_output

        inp.adapter = _ScrubbingAdapter()
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))
        proposer_result = ProposerResult()
        msg = PatchOutput(proposer_result=proposer_result)

        mock_client = _mock_agent_for(ValidatorReport(objections=[]))

        with (
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
        ):
            asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        # Validator addendum was applied to instructions
        instructions = mock_client.as_agent.call_args.kwargs["instructions"]
        assert "Validator addendum" in instructions
        result = ctx.messages[0]
        assert isinstance(result, ValidatorOutput)


class TestAdapterPrecheckDiff:
    """Issue #14 / ADR-0007 follow-up: PlatformAdapter.proposer_precheck hook.

    Adapters that need mechanical enforcement of freeze-list / structural-mutation
    rules contribute objections through `proposer_precheck`, which runs after
    surface+syntax checks and before the adversarial LLM validator. A non-empty
    return value blocks the iteration without invoking the LLM.
    """

    def _setup_repo_with_edit(self, tmp_path: Path) -> tuple[IterationInput, str]:
        from clo.core.git_ops import add_and_commit, get_head_sha, init_repo

        # Build the manifest first — _make_manifest writes baseline content
        # to plugin/prompts/main.md, so any later edit becomes the diff.
        manifest = _make_manifest(tmp_path)
        init_repo(tmp_path)
        add_and_commit("baseline", cwd=tmp_path)
        baseline_ref = get_head_sha(cwd=tmp_path)
        # Real on-disk edit so get_diff_stat / get_diff_text both see something.
        (tmp_path / "plugin" / "prompts" / "main.md").write_text("Modified prompt content")
        inp = IterationInput(
            repo_path=tmp_path,
            worktree_path=tmp_path,
            manifest=manifest,
            policy=Policy(objective={"primary_metric": "f1", "direction": "maximize"}),
            adapter=GenericPlatformAdapter(),
            baseline_eval=EvaluationResult(aggregate_metrics={"f1": 0.85}),
            run_id="run-test",
            experiment_id="exp-001",
            baseline_ref=baseline_ref,
        )
        return inp, baseline_ref

    def test_objection_blocks_without_invoking_llm(self, tmp_path: Path) -> None:
        inp, _ = self._setup_repo_with_edit(tmp_path)

        class _StrictAdapter(GenericPlatformAdapter):
            seen_diff: str = ""

            def proposer_precheck(
                self, diff_text: str, _run: object
            ) -> list[ProposerCheckObjection]:
                # Record the diff to assert the hook sees real content.
                _StrictAdapter.seen_diff = diff_text
                return [ProposerCheckObjection(severity="high", message="freeze-list violation")]

        inp.adapter = _StrictAdapter()
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))
        msg = PatchOutput(proposer_result=ProposerResult())

        # If the LLM client were called this would raise — no mock is installed.
        asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        # Hard rejection — same path as surface/syntax violations: loop back to proposer.
        assert isinstance(result, PlanResult)
        assert ctx.get_state("proposer_check_attempts") == 1
        directive = ctx.get_state("_validator_directive")
        assert "freeze-list violation" in directive
        # Hook saw the actual unified diff, not an empty string.
        assert "Modified prompt content" in _StrictAdapter.seen_diff

    def test_default_adapter_is_noop(self, tmp_path: Path) -> None:
        inp, _ = self._setup_repo_with_edit(tmp_path)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))
        msg = PatchOutput(proposer_result=ProposerResult())

        mock_client = _mock_agent_for(ValidatorReport(objections=[]))
        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        # GenericPlatformAdapter.proposer_precheck returns []: pre-check passes,
        # adversarial validator runs and (with no objections) emits ValidatorOutput.
        result = ctx.messages[0]
        assert isinstance(result, ValidatorOutput)
        assert result.blocked is False


class _RecordingAdapter(GenericPlatformAdapter):
    """Tracks every (role, output_type) pair seen by post_process and stamps a marker."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, str]] = []

    def post_process(self, role: AgentRole, _ctx: object, agent_output: BaseModel) -> BaseModel:
        self.calls.append((role, type(agent_output).__name__))
        # Mutate role-specific scalar fields so downstream consumers can observe scrubbing.
        if role == "patch_proposer" and isinstance(agent_output, PatchOutput):
            if agent_output.proposer_result is not None:
                agent_output.proposer_result.rationale = "[scrubbed-proposer]"
        elif role == "experiment_planner" and isinstance(agent_output, PlanResult):
            agent_output.experiment_plan.hypothesis = "[scrubbed-planner]"
        elif role == "success_evaluator" and isinstance(agent_output, SuccessEvalOutput):
            agent_output.success_analysis.success_summary = "[scrubbed-success]"
        elif role == "failure_evaluator" and isinstance(agent_output, FailureEvalOutput):
            agent_output.failure_analysis.diagnosis = "[scrubbed-failure]"
        return agent_output


class TestPostProcessHook:
    """Each agent executor must apply adapter.post_process at its emit point.

    Acceptance criteria from issue #10: every agent executor calls post_process
    with its own role; downstream consumers read the post-processed messages.
    """

    def test_planner_post_processed(self, tmp_path: Path) -> None:
        msg = _make_iteration_input(tmp_path)
        adapter = _RecordingAdapter()
        msg.adapter = adapter
        ctx = MockContext()
        mock_client = _mock_agent_for(ExperimentPlan(hypothesis="raw"))
        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(experiment_planner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]
        assert ("experiment_planner", "PlanResult") in adapter.calls
        result = ctx.messages[0]
        assert isinstance(result, PlanResult)
        assert result.experiment_plan.hypothesis == "[scrubbed-planner]"

    def test_proposer_post_processed(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        adapter = _RecordingAdapter()
        inp.adapter = adapter
        plan = ExperimentPlan(
            hypothesis="h",
            target_surfaces=["prompt.main"],
            change_strategy="s",
            expected_impact="i",
        )
        msg = PlanResult(experiment_plan=plan)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)
        mock_client = _mock_agent_for(ProposerResult(rationale="raw"))
        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]
        assert ("patch_proposer", "PatchOutput") in adapter.calls
        result = ctx.messages[0]
        assert isinstance(result, PatchOutput)
        assert result.proposer_result is not None
        assert result.proposer_result.rationale == "[scrubbed-proposer]"

    def test_success_evaluator_post_processed(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        adapter = _RecordingAdapter()
        inp.adapter = adapter
        msg = EvalOutput(
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
            proposer_result=ProposerResult(rationale="d"),
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)
        mock_client = _mock_agent_for(SuccessAnalysis(lesson="raw lesson", success_summary="raw"))
        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(success_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]
        assert ("success_evaluator", "SuccessEvalOutput") in adapter.calls
        result = ctx.messages[0]
        assert isinstance(result, SuccessEvalOutput)
        assert result.success_analysis.success_summary == "[scrubbed-success]"

    def test_failure_evaluator_post_processed(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        adapter = _RecordingAdapter()
        inp.adapter = adapter
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=1),
            proposer_result=ProposerResult(rationale="d"),
            comparable=False,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)
        ctx.set_state("repair_history", [])
        # repair_target=revise so we don't loop back to proposer
        mock_client = _mock_agent_for(
            FailureAnalysis(
                diagnosis="raw diag",
                repair_target="revise",
                revise_direction="try other",
            )
        )
        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(failure_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]
        assert ("failure_evaluator", "FailureEvalOutput") in adapter.calls
        result = ctx.messages[0]
        assert isinstance(result, FailureEvalOutput)
        assert result.failure_analysis.diagnosis == "[scrubbed-failure]"


def _mock_agent_for_with_usage(
    value: BaseModel, *, input_tokens: int, output_tokens: int
) -> MagicMock:
    """Like _mock_agent_for, but stamps ``usage_details`` on the response.

    Mirrors the shape ``agent_framework`` exposes after a real run:
    a TypedDict with ``input_token_count`` / ``output_token_count``.
    """
    mock_response = MagicMock()
    mock_response.value = value
    mock_response.usage_details = {
        "input_token_count": input_tokens,
        "output_token_count": output_tokens,
        "total_token_count": input_tokens + output_tokens,
    }
    mock_agent = MagicMock()
    mock_agent.run = AsyncMock(return_value=mock_response)
    mock_client = MagicMock()
    mock_client.as_agent.return_value = mock_agent
    return mock_client


class TestCostTrackerWiring:
    """Issue #15: per-call agent token usage feeds the iteration's CostTracker.

    Tests assert at the LLM boundary (ADR-0003): no real LLM calls. The mock
    agent response stamps ``usage_details`` the way ``agent_framework`` does,
    and the executor must read it and record cost via ``CostTracker``.
    """

    def test_planner_records_usage(self, tmp_path: Path) -> None:
        from clo.llm import CostTracker

        inp = _make_iteration_input(tmp_path)
        tracker = CostTracker()
        inp.cost_tracker = tracker
        # gpt-4o pricing: 0.0025 / 0.01 per 1K tokens.
        inp.policy.optimizer.deployment = "gpt-4o"

        ctx = MockContext()
        canned = ExperimentPlan(hypothesis="h")
        mock_client = _mock_agent_for_with_usage(canned, input_tokens=1000, output_tokens=500)

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(experiment_planner_executor._original_func(inp, ctx))  # type: ignore[attr-defined]

        assert tracker.total_calls == 1
        assert tracker.total_input_tokens == 1000
        assert tracker.total_output_tokens == 500
        # 1000/1000 * 0.0025 + 500/1000 * 0.01 = 0.0025 + 0.005 = 0.0075
        assert tracker.total_cost_usd > 0
        assert tracker.total_cost_usd == pytest.approx(0.0075)

    def test_proposer_records_usage(self, tmp_path: Path) -> None:
        from clo.llm import CostTracker

        inp = _make_iteration_input(tmp_path)
        tracker = CostTracker()
        inp.cost_tracker = tracker
        inp.policy.optimizer.deployment = "gpt-4o"

        plan = ExperimentPlan(
            hypothesis="h",
            target_surfaces=["prompt.main"],
            change_strategy="s",
            expected_impact="i",
        )
        msg = PlanResult(experiment_plan=plan)
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)

        mock_client = _mock_agent_for_with_usage(
            ProposerResult(rationale="done"), input_tokens=200, output_tokens=100
        )
        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert tracker.total_calls == 1
        assert tracker.total_cost_usd > 0

    def test_validator_records_usage(self, tmp_path: Path) -> None:
        from clo.llm import CostTracker

        inp = _make_iteration_input(tmp_path)
        tracker = CostTracker()
        inp.cost_tracker = tracker
        inp.policy.optimizer.deployment = "gpt-4o"

        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))
        msg = PatchOutput(proposer_result=ProposerResult())

        mock_client = _mock_agent_for_with_usage(
            ValidatorReport(objections=[]), input_tokens=300, output_tokens=50
        )
        with (
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
        ):
            asyncio.run(validator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert tracker.total_calls == 1
        assert tracker.total_cost_usd > 0

    def test_success_evaluator_records_usage(self, tmp_path: Path) -> None:
        from clo.llm import CostTracker

        inp = _make_iteration_input(tmp_path)
        tracker = CostTracker()
        inp.cost_tracker = tracker
        inp.policy.optimizer.deployment = "gpt-4o"

        msg = EvalOutput(
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
            proposer_result=ProposerResult(rationale="r"),
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))

        mock_client = _mock_agent_for_with_usage(
            SuccessAnalysis(lesson="l", success_summary="s"),
            input_tokens=400,
            output_tokens=100,
        )
        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(success_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert tracker.total_calls == 1
        assert tracker.total_cost_usd > 0

    def test_failure_evaluator_records_usage(self, tmp_path: Path) -> None:
        from clo.llm import CostTracker

        inp = _make_iteration_input(tmp_path)
        tracker = CostTracker()
        inp.cost_tracker = tracker
        inp.policy.optimizer.deployment = "gpt-4o"

        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=1),
            proposer_result=ProposerResult(rationale="d"),
            comparable=False,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)
        ctx.set_state("repair_history", [])

        mock_client = _mock_agent_for_with_usage(
            FailureAnalysis(diagnosis="d", repair_target="revise", revise_direction="try other"),
            input_tokens=600,
            output_tokens=120,
        )
        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(failure_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert tracker.total_calls == 1
        assert tracker.total_cost_usd > 0

    def test_memory_summarizer_records_usage(self, tmp_path: Path) -> None:
        from clo.llm import CostTracker
        from clo.models.agents import Lesson, MemoryUpdate

        inp = _make_iteration_input(tmp_path)
        tracker = CostTracker()
        inp.cost_tracker = tracker
        inp.policy.optimizer.deployment = "gpt-4o"

        msg = SuccessEvalOutput(
            success_analysis=SuccessAnalysis(lesson="l", success_summary="s"),
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
            proposer_result=ProposerResult(rationale="r"),
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))

        mock_client = _mock_agent_for_with_usage(
            MemoryUpdate(lessons=[Lesson(title="t", body="b")]),
            input_tokens=800,
            output_tokens=200,
        )
        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert tracker.total_calls == 1
        assert tracker.total_cost_usd > 0

    def test_no_tracker_does_not_raise(self, tmp_path: Path) -> None:
        """Older callers that don't thread a tracker still work — silent no-op."""
        inp = _make_iteration_input(tmp_path)
        assert inp.cost_tracker is None
        ctx = MockContext()
        canned = ExperimentPlan(hypothesis="h")
        mock_client = _mock_agent_for_with_usage(canned, input_tokens=10, output_tokens=5)

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(experiment_planner_executor._original_func(inp, ctx))  # type: ignore[attr-defined]

        # No crash; planner produced its output normally.
        assert isinstance(ctx.messages[0], PlanResult)

    def test_missing_usage_details_no_op(self, tmp_path: Path) -> None:
        """Responses without usage_details (some providers) don't poison the tracker."""
        from clo.llm import CostTracker

        inp = _make_iteration_input(tmp_path)
        tracker = CostTracker()
        inp.cost_tracker = tracker
        ctx = MockContext()

        # Default _mock_agent_for has no usage_details on the MagicMock response.
        canned = ExperimentPlan(hypothesis="h")
        mock_response = MagicMock(spec=["value"])  # explicitly omits usage_details
        mock_response.value = canned
        mock_agent = MagicMock()
        mock_agent.run = AsyncMock(return_value=mock_response)
        mock_client = MagicMock()
        mock_client.as_agent.return_value = mock_agent

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(experiment_planner_executor._original_func(inp, ctx))  # type: ignore[attr-defined]

        assert tracker.total_calls == 0
        assert tracker.total_cost_usd == 0.0
