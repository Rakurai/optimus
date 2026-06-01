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
)
from clo.messages import (
    AbandonSignal,
    EvalOutput,
    FailureEvalOutput,
    IterationInput,
    IterationOutput,
    PlanResult,
    ProposerOutput,
    RepairRequest,
    RouterOutput,
    SuccessEvalOutput,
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

    def test_handles_none_response_emits_planner_malformed(self, tmp_path: Path) -> None:
        """An empty/malformed planner response burns out the schema-retry loop
        and dispatches a ``planner_malformed`` AbandonSignal (PRD #17 Slice 2)."""
        msg = _make_iteration_input(tmp_path)
        # Tighten the cap so the test exercises burnout quickly.
        msg.policy.stop_conditions.schema_retry_cap = 1
        ctx = MockContext()
        mock_client = _mock_agent_for(ExperimentPlan(hypothesis="dummy"))
        mock_client.as_agent.return_value.run = AsyncMock(
            return_value=MagicMock(value=None, text="")
        )

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(experiment_planner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        from clo.messages import AbandonSignal
        from clo.models.abandon_envelope import RoleMalformedPayload

        assert isinstance(result, AbandonSignal)
        assert isinstance(result.envelope, RoleMalformedPayload)
        assert result.envelope.reason == "planner_malformed"
        # cap=1 → 2 attempts before burnout.
        assert result.envelope.retry_count == 1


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

        with (
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
            # Stub the mechanical pre-check's diff reads — tmp_path is not a real
            # git repo, and the proposer Role's Check stage runs inline now.
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.workflow.executors.get_diff_text", return_value=""),
        ):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert len(ctx.messages) == 1
        result = ctx.messages[0]
        assert isinstance(result, ProposerOutput)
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
        assert isinstance(result, ProposerOutput)
        assert result.validation_failure == ["stop_recommended"]

    def test_none_response_emits_proposer_malformed(self, tmp_path: Path) -> None:
        """Persistent malformed proposer output burns out the proposer-role
        loop's schema-retry path and dispatches a ``proposer_malformed``
        envelope rather than the legacy ``proposer_check_burnout`` payload
        (PRD #17 Slice 2)."""
        inp = _make_iteration_input(tmp_path)
        # Tighten the cap so we burn out quickly.
        inp.policy.stop_conditions.proposer_check_retry_cap = 1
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
        mock_client.as_agent.return_value.run = AsyncMock(
            return_value=MagicMock(value=None, text="")
        )

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, AbandonSignal)
        from clo.models.abandon_envelope import RoleMalformedPayload

        assert isinstance(result.envelope, RoleMalformedPayload)
        assert result.envelope.reason == "proposer_malformed"
        # cap=1 → 2 attempts before burnout.
        assert result.envelope.retry_count == 2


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

    def test_handles_none_response_emits_success_evaluator_malformed(self, tmp_path: Path) -> None:
        """Persistent malformed success-evaluator output → schema-retry burnout
        → ``success_evaluator_malformed`` AbandonSignal (PRD #17 Slice 2)."""
        inp = _make_iteration_input(tmp_path)
        inp.policy.stop_conditions.schema_retry_cap = 1
        msg = EvalOutput(
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
            proposer_result=ProposerResult(rationale="x"),
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)

        mock_client = _mock_agent_for(SuccessAnalysis(lesson="x", success_summary="y"))
        mock_client.as_agent.return_value.run = AsyncMock(
            return_value=MagicMock(value=None, text="")
        )

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(success_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        from clo.models.abandon_envelope import RoleMalformedPayload

        assert isinstance(result, AbandonSignal)
        assert isinstance(result.envelope, RoleMalformedPayload)
        assert result.envelope.reason == "success_evaluator_malformed"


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
        ctx.set_state("failure_evaluator.repair_history", [])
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
        # Repair path emits a typed RepairRequest to loop back to patch_proposer.
        assert isinstance(result, RepairRequest)
        assert result.failure_analysis.repair_direction == "Use r'\\d+' instead of '\\d+'"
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
        ctx.set_state("failure_evaluator.repair_history", [])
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
        ctx.set_state("failure_evaluator.repair_history", ["attempt1", "attempt2", "attempt3"])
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
        assert result.envelope.reason == "repair_burnout"

    def test_handles_none_response_emits_failure_evaluator_malformed(self, tmp_path: Path) -> None:
        """Persistent malformed failure-evaluator output → schema-retry burnout
        → ``failure_evaluator_malformed`` AbandonSignal (PRD #17 Slice 2)."""
        inp = _make_iteration_input(tmp_path)
        inp.policy.stop_conditions.schema_retry_cap = 1
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=1),
            proposer_result=ProposerResult(rationale="x"),
            comparable=False,
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)
        ctx.set_state("repair_attempts", 0)
        ctx.set_state("failure_evaluator.repair_history", [])
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))

        mock_client = _mock_agent_for(
            FailureAnalysis(diagnosis="x", repair_target="repair", repair_direction="y")
        )
        mock_client.as_agent.return_value.run = AsyncMock(
            return_value=MagicMock(value=None, text="")
        )

        with patch("clo.agents.factory.get_openai_client", return_value=mock_client):
            asyncio.run(failure_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        from clo.models.abandon_envelope import RoleMalformedPayload

        assert isinstance(result, AbandonSignal)
        assert isinstance(result.envelope, RoleMalformedPayload)
        assert result.envelope.reason == "failure_evaluator_malformed"
        # cap=1 → 2 attempts before burnout.
        assert result.envelope.retry_count == 1


class TestMemorySummarizerExecutor:
    """Exercise the executor with the LLM summarizer stubbed to ``None``.

    The fallback path (``_fallback_memory_update``) renders the deterministic
    update; these tests verify outcome routing and record construction. The
    one test that exercises the LLM agent (``test_summarizer_agent_invoked_when_llm_available``)
    patches at the factory boundary instead.
    """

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

        with patch(
            "clo.workflow.executors._run_memory_summarizer_agent",
            new=AsyncMock(return_value=None),
        ):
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

        with patch(
            "clo.workflow.executors._run_memory_summarizer_agent",
            new=AsyncMock(return_value=None),
        ):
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
        from clo.models.abandon_envelope import ProposerCheckBurnoutPayload

        inp = _make_iteration_input(tmp_path)
        envelope = ProposerCheckBurnoutPayload(llm_prose="surface violation")
        msg = AbandonSignal(envelope=envelope)
        ctx = MockContext()
        store_iteration_context(ctx, inp)

        with patch(
            "clo.workflow.executors._run_memory_summarizer_agent",
            new=AsyncMock(return_value=None),
        ):
            asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        output = ctx.outputs[0]
        assert isinstance(output, IterationOutput)
        assert output.kind == "abandoned"
        assert output.abandon_envelope is envelope
        assert output.experiment_record is None

    def test_abandoned_outcome_produces_failed_direction_with_marker(self, tmp_path: Path) -> None:
        """Abandoned iterations write to failed_directions.md with the [abandoned: <reason>] marker."""
        from clo.models.abandon_envelope import RepairBurnoutPayload
        from clo.models.agents import FailureAnalysis as _FA

        inp = _make_iteration_input(tmp_path)
        msg = AbandonSignal(
            envelope=RepairBurnoutPayload(
                final_failure=_FA(
                    diagnosis="three repairs all failed",
                    repair_target="repair",
                ),
                repair_attempts=3,
            )
        )
        ctx = MockContext()
        store_iteration_context(ctx, inp)

        with patch(
            "clo.workflow.executors._run_memory_summarizer_agent",
            new=AsyncMock(return_value=None),
        ):
            asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        output = ctx.outputs[0]
        assert output.kind == "abandoned"
        assert output.memory_update is not None
        assert len(output.memory_update.failed_directions) >= 1
        # Marker is the discriminator the planner reads to spot abandon patterns.
        assert any(
            d.title.startswith("[abandoned: repair_burnout]")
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

        with patch(
            "clo.workflow.executors._run_memory_summarizer_agent",
            new=AsyncMock(return_value=None),
        ):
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


class TestProposerRoleCheckStage:
    """Integration tests for the proposer Role's Check stage running inline
    within ``patch_proposer_executor`` (PRD #16 Slice 4).

    The Check loop's state-machine transitions are unit-tested in
    ``test_proposer_role_loop.py``. These tests verify the executor's wiring
    of that loop to: the agent factory, the framework-floor mechanical
    pre-check, and the adapter's umbrella ``proposer_check`` hook. The
    legacy ``validator_executor`` is gone; an iteration that today would
    have produced a Check-stage burnout emits ``AbandonSignal`` directly.
    """

    def test_check_burnout_emits_abandon_signal(self, tmp_path: Path) -> None:
        """When the adapter's ``proposer_check`` keeps returning feedback
        past the retry cap, the executor emits ``AbandonSignal`` with
        ``reason="proposer_check_burnout"`` carrying the final feedback.
        """
        inp = _make_iteration_input(tmp_path)
        # Tighten the budget so this test runs in a few attempts.
        inp.policy.stop_conditions.proposer_check_retry_cap = 1

        class _AlwaysObjectsAdapter(GenericPlatformAdapter):
            def proposer_check(self, _diff_text, _ctx, _plan, _prior) -> str | None:
                return "still bad — please rework"

        inp.adapter = _AlwaysObjectsAdapter()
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

        mock_client = _mock_agent_for(ProposerResult(rationale="x"))
        with (
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.workflow.executors.get_diff_text", return_value=""),
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
        ):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, AbandonSignal)
        assert result.envelope.reason == "proposer_check_burnout"
        from clo.models.abandon_envelope import ProposerCheckBurnoutPayload

        assert isinstance(result.envelope, ProposerCheckBurnoutPayload)
        assert "still bad" in result.envelope.llm_prose

    def test_adapter_objection_is_retried_then_passes(self, tmp_path: Path) -> None:
        """First adapter call returns feedback, second returns None — the
        proposer agent runs twice, the second ProposerOutput is emitted.
        """
        inp = _make_iteration_input(tmp_path)
        inp.policy.stop_conditions.proposer_check_retry_cap = 2

        feedback_seq: list[str | None] = ["fix the rationale", None]
        seen_priors: list[int] = []

        class _OnceObjectsAdapter(GenericPlatformAdapter):
            def proposer_check(
                self, _diff_text, _ctx, _plan, prior_failed_attempts: int
            ) -> str | None:
                seen_priors.append(prior_failed_attempts)
                return feedback_seq.pop(0) if feedback_seq else None

        inp.adapter = _OnceObjectsAdapter()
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

        mock_client = _mock_agent_for(ProposerResult(rationale="x"))
        with (
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.workflow.executors.get_diff_text", return_value=""),
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
        ):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, ProposerOutput)
        # Adapter saw prior_failed_attempts=0 then =1.
        assert seen_priors == [0, 1]
        # Proposer agent invoked twice — once for the original try, once after feedback.
        assert mock_client.as_agent.return_value.run.call_count == 2

    def test_adapter_proposer_precheck_failure_retries_then_passes(self, tmp_path: Path) -> None:
        """When ``proposer_precheck`` returns objections on the first attempt
        but is empty on the second, the executor retries and emits
        ``ProposerOutput`` from the clean attempt — driven by the inline
        Check loop, not a separate validator node.
        """
        inp = _make_iteration_input(tmp_path)
        inp.policy.stop_conditions.proposer_check_retry_cap = 2

        objection_seq: list[list[ProposerCheckObjection]] = [
            [ProposerCheckObjection(severity="high", message="freeze-list violation")],
            [],
        ]

        class _RetryingAdapter(GenericPlatformAdapter):
            def proposer_precheck(self, _diff_text, _ctx) -> list[ProposerCheckObjection]:
                return objection_seq.pop(0) if objection_seq else []

        inp.adapter = _RetryingAdapter()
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

        mock_client = _mock_agent_for(ProposerResult(rationale="ok"))
        with (
            patch(
                "clo.workflow.executors.get_diff_stat",
                return_value=["plugin/prompts/main.md"],
            ),
            patch(
                "clo.workflow.executors.get_diff_text",
                return_value="diff content",
            ),
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
        ):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, ProposerOutput)
        # Two proposer runs: the second was triggered by the mechanical objection.
        assert mock_client.as_agent.return_value.run.call_count == 2

    def test_clean_first_attempt_emits_proposer_output_no_retry(self, tmp_path: Path) -> None:
        """Generic adapter + clean diff = single attempt, ProposerOutput emitted."""
        inp = _make_iteration_input(tmp_path)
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

        mock_client = _mock_agent_for(ProposerResult(rationale="ok"))
        with (
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.workflow.executors.get_diff_text", return_value=""),
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
        ):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, ProposerOutput)
        # Single proposer run when the first attempt is clean.
        assert mock_client.as_agent.return_value.run.call_count == 1


class _RecordingAdapter(GenericPlatformAdapter):
    """Tracks every (role, output_type) pair seen by post_process and stamps a marker."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, str]] = []

    def post_process(self, role: AgentRole, _ctx: object, agent_output: BaseModel) -> BaseModel:
        self.calls.append((role, type(agent_output).__name__))
        # Mutate role-specific scalar fields so downstream consumers can observe scrubbing.
        if role == "patch_proposer" and isinstance(agent_output, ProposerOutput):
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
        with (
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.workflow.executors.get_diff_text", return_value=""),
        ):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]
        assert ("patch_proposer", "ProposerOutput") in adapter.calls
        result = ctx.messages[0]
        assert isinstance(result, ProposerOutput)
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
        ctx.set_state("failure_evaluator.repair_history", [])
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
        with (
            patch("clo.agents.factory.get_openai_client", return_value=mock_client),
            patch("clo.workflow.executors.get_diff_stat", return_value=[]),
            patch("clo.workflow.executors.get_diff_text", return_value=""),
        ):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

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
        ctx.set_state("failure_evaluator.repair_history", [])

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
