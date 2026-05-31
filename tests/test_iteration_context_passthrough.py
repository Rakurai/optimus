"""Issue #19 acceptance: every executor passes the SAME IterationContext
instance to its adapter hook for the iteration — no per-site reconstruction.

Recording adapter captures the ``id()`` of the ``ctx`` argument it sees from
each hook; the test asserts the set has exactly one element after running each
executor against a single iteration context.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import BaseModel

from clo.adapters.base import AgentRole
from clo.adapters.generic import GenericPlatformAdapter
from clo.messages import (
    EvalOutput,
    FailureEvalOutput,
    IterationContext,
    IterationInput,
    PatchOutput,
    PlanResult,
    RouterOutput,
    SuccessEvalOutput,
    ValidatorReport,
    get_iteration_context,
    store_iteration_context,
)
from clo.models.agents import ExperimentPlan, FailureAnalysis, ProposerResult, SuccessAnalysis
from clo.models.evaluation import EvaluationResult, RunnerOutput
from clo.models.manifest import Manifest
from clo.models.policy import Policy
from clo.workflow.executors import (
    experiment_planner_executor,
    failure_evaluator_executor,
    patch_proposer_executor,
    success_evaluator_executor,
    validator_executor,
)


class _RecordingContextAdapter(GenericPlatformAdapter):
    """Records the id() of every IterationContext argument seen by adapter hooks."""

    def __init__(self) -> None:
        super().__init__()
        self.ctx_ids: set[int] = set()
        self.hooks_called: list[str] = []

    def context_provider_for_planner(self, ctx, msg):  # type: ignore[override]
        self.ctx_ids.add(id(ctx))
        self.hooks_called.append("planner")
        return None

    def context_provider_for_proposer(self, ctx, msg):  # type: ignore[override]
        self.ctx_ids.add(id(ctx))
        self.hooks_called.append("proposer")
        return None

    def context_provider_for_success_evaluator(self, ctx, msg):  # type: ignore[override]
        self.ctx_ids.add(id(ctx))
        self.hooks_called.append("success_evaluator")
        return None

    def context_provider_for_failure_evaluator(self, ctx, msg):  # type: ignore[override]
        self.ctx_ids.add(id(ctx))
        self.hooks_called.append("failure_evaluator")
        return None

    def context_provider_for_memory_summarizer(self, ctx, msg):  # type: ignore[override]
        self.ctx_ids.add(id(ctx))
        self.hooks_called.append("memory_summarizer")
        return None

    def proposer_precheck(self, _diff_text, ctx):  # type: ignore[override]
        self.ctx_ids.add(id(ctx))
        self.hooks_called.append("proposer_precheck")
        return []

    def post_process(self, _role: AgentRole, ctx, agent_output: BaseModel) -> BaseModel:
        self.ctx_ids.add(id(ctx))
        self.hooks_called.append(f"post_process:{_role}")
        return agent_output


class _MockCtx:
    def __init__(self) -> None:
        self.messages: list[Any] = []
        self.outputs: list[Any] = []
        self._state: dict[str, Any] = {}

    async def send_message(self, msg: Any) -> None:
        self.messages.append(msg)

    async def yield_output(self, output: Any) -> None:
        self.outputs.append(output)

    def set_state(self, key: str, value: Any) -> None:
        self._state[key] = value

    def get_state(self, key: str) -> Any:
        return self._state.get(key)


def _mock_for(value: BaseModel) -> MagicMock:
    response = MagicMock()
    response.value = value
    agent = MagicMock()
    agent.run = AsyncMock(return_value=response)
    client = MagicMock()
    client.as_agent.return_value = agent
    return client


def _make_input(tmp_path: Path, adapter: _RecordingContextAdapter) -> IterationInput:
    prompt_path = tmp_path / "plugin" / "prompts" / "main.md"
    prompt_path.parent.mkdir(parents=True, exist_ok=True)
    prompt_path.write_text("baseline\n")
    manifest = Manifest(
        id="test",
        name="Test",
        runtime={"type": "cli", "entrypoint": "python plugin/run.py"},
        evaluation={"evaluator": "clo/evaluator.py"},
        surface=[{"id": "prompt.main", "kind": "prompt", "path": "plugin/prompts/main.md"}],
    )
    return IterationInput(
        repo_path=tmp_path,
        worktree_path=tmp_path,
        manifest=manifest,
        policy=Policy(objective={"primary_metric": "f1", "direction": "maximize"}),
        adapter=adapter,
        baseline_eval=EvaluationResult(aggregate_metrics={"f1": 0.85}),
        run_id="run-test",
        experiment_id="exp-001",
        baseline_ref="HEAD",
    )


def test_same_iteration_context_threaded_through_every_hook(tmp_path: Path) -> None:
    adapter = _RecordingContextAdapter()
    inp = _make_input(tmp_path, adapter)
    ctx = _MockCtx()

    # 1. planner — first executor; stores iteration context for the run.
    with patch(
        "clo.agents.factory.get_openai_client",
        return_value=_mock_for(ExperimentPlan(hypothesis="h")),
    ):
        asyncio.run(experiment_planner_executor._original_func(inp, ctx))  # type: ignore[attr-defined]

    plan = ExperimentPlan(
        hypothesis="h",
        target_surfaces=["prompt.main"],
        change_strategy="s",
        expected_impact="i",
    )
    plan_msg = PlanResult(experiment_plan=plan)
    ctx.set_state("experiment_plan", plan)

    # 2. proposer
    with patch(
        "clo.agents.factory.get_openai_client",
        return_value=_mock_for(ProposerResult(rationale="r")),
    ):
        asyncio.run(patch_proposer_executor._original_func(plan_msg, ctx))  # type: ignore[attr-defined]

    # 3. validator (proposer-critic stage; reuses context_provider_for_proposer)
    with (
        patch(
            "clo.agents.factory.get_openai_client",
            return_value=_mock_for(ValidatorReport(objections=[])),
        ),
        patch("clo.workflow.executors.get_diff_stat", return_value=[]),
    ):
        asyncio.run(
            validator_executor._original_func(  # type: ignore[attr-defined]
                PatchOutput(proposer_result=ProposerResult(rationale="r")),
                ctx,
            )
        )

    # 4. success evaluator
    with patch(
        "clo.agents.factory.get_openai_client",
        return_value=_mock_for(SuccessAnalysis(lesson="L", success_summary="S")),
    ):
        asyncio.run(
            success_evaluator_executor._original_func(  # type: ignore[attr-defined]
                EvalOutput(
                    evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
                    proposer_result=ProposerResult(rationale="r"),
                ),
                ctx,
            )
        )

    # 5. failure evaluator
    with patch(
        "clo.agents.factory.get_openai_client",
        return_value=_mock_for(
            FailureAnalysis(diagnosis="d", repair_target="revise", revise_direction="rd")
        ),
    ):
        asyncio.run(
            failure_evaluator_executor._original_func(  # type: ignore[attr-defined]
                RouterOutput(
                    runner_output=RunnerOutput(exit_code=1, stdout="", stderr=""),
                    proposer_result=ProposerResult(rationale="r"),
                    comparable=False,
                ),
                ctx,
            )
        )

    # The iteration context retrieved from workflow state must be the same
    # instance that every adapter hook saw. No per-site reconstruction.
    iteration_ctx: IterationContext = get_iteration_context(ctx)
    assert adapter.ctx_ids == {id(iteration_ctx)}, (
        f"adapter hooks saw {len(adapter.ctx_ids)} distinct contexts; "
        f"expected exactly one (the per-iteration IterationContext). "
        f"Hooks called: {adapter.hooks_called}"
    )

    # Sanity: every per-role context_provider hook fired at least once across the iteration.
    fired = set(adapter.hooks_called)
    assert "planner" in fired
    assert "proposer" in fired  # patch_proposer + validator both call this
    assert "success_evaluator" in fired
    assert "failure_evaluator" in fired
