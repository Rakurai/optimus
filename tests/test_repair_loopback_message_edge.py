"""Issue #20 acceptance: repair-direction text reaches the proposer via a
typed ``RepairRequest`` message — not via a state-bag slot.

Runs ``failure_evaluator_executor`` with a ``repair`` analysis, then runs
``patch_proposer_executor`` with the ``RepairRequest`` it emitted, and asserts
the proposer's session instructions contain the ``repair_direction`` text.
The adapter context provider records what the proposer sees.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import BaseModel

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.messages import (
    IterationInput,
    RepairRequest,
    RouterOutput,
    store_iteration_context,
)
from clo.models.agents import ExperimentPlan, FailureAnalysis, ProposerResult
from clo.models.evaluation import EvaluationResult, RunnerOutput
from clo.models.manifest import Manifest
from clo.models.policy import Policy
from clo.workflow.executors import (
    _FAILURE_EVAL_REPAIR_HISTORY_KEY,
    _PLAN_STATE_KEY,
    _REPAIR_ATTEMPTS_KEY,
    failure_evaluator_executor,
    patch_proposer_executor,
)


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


def _make_input(tmp_path: Path) -> IterationInput:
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
        adapter=CLISubprocessAdapter(),
        baseline_eval=EvaluationResult(aggregate_metrics={"f1": 0.85}),
        run_id="run-test",
        experiment_id="exp-001",
        baseline_ref="HEAD",
    )


def test_repair_direction_reaches_proposer_via_message_edge(tmp_path: Path) -> None:
    inp = _make_input(tmp_path)
    ctx = _MockCtx()

    # Seed iteration context + plan as planner would have.
    store_iteration_context(ctx, inp)
    plan = ExperimentPlan(
        hypothesis="raise the bar",
        target_surfaces=["prompt.main"],
        change_strategy="rewrite the rubric",
        expected_impact="+5pp f1",
    )
    ctx.set_state(_PLAN_STATE_KEY, plan)

    repair_direction = "tighten the rubric — explicitly handle null inputs"
    analysis = FailureAnalysis(
        diagnosis="rubric too loose",
        repair_target="repair",
        repair_direction=repair_direction,
    )

    # Drive failure_evaluator → it should emit a PlanResult carrying analysis.
    with patch(
        "clo.agents.factory.get_openai_client",
        return_value=_mock_for(analysis),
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

    assert len(ctx.messages) == 1
    repair_msg = ctx.messages[0]
    assert isinstance(repair_msg, RepairRequest)
    assert repair_msg.failure_analysis.repair_direction == repair_direction
    # First repair attempt → no prior attempts on the edge.
    assert repair_msg.prior_repair_attempts == []

    # No state-slot handoff to the proposer.
    assert ctx.get_state("_repair_provider") is None
    # repair counters should have advanced; the repair-history slot is
    # private to failure_evaluator (proposer reads from the message edge).
    assert ctx.get_state(_REPAIR_ATTEMPTS_KEY) == 1
    assert ctx.get_state(_FAILURE_EVAL_REPAIR_HISTORY_KEY) == [repair_direction]

    # Now drive patch_proposer with the loopback PlanResult and capture what the
    # composed context provider injects into the agent's session instructions.
    captured_instructions: list[str] = []

    class _RecordingSessionContext:
        def __init__(self) -> None:
            self.instructions: list[str] | None = None

    fake_session_ctx = _RecordingSessionContext()

    real_create_agent_factory = MagicMock()

    async def _fake_run(*_args: Any, **_kwargs: Any) -> MagicMock:
        # Drive each provider through before_run with a fresh session context
        # so we can read what they appended.
        return real_create_agent_factory.last_response

    real_create_agent_factory.last_response = MagicMock(value=ProposerResult(rationale="r"))

    # Patch the agent factory to capture the composite provider it receives,
    # then run it manually.
    seen_providers: list[Any] = []

    def _fake_create_patch_proposer_agent(
        _deployment: Any,
        _skills: Any,
        *,
        context_providers: list[Any],
        addendum: str = "",
    ) -> MagicMock:
        seen_providers.extend(context_providers)
        agent = MagicMock()
        agent.run = AsyncMock(return_value=MagicMock(value=ProposerResult(rationale="r")))
        return agent

    # The proposer Role's Check stage runs inline (PRD #16 Slice 4) and reads
    # the worktree diff before invoking ``adapter.proposer_check``. Stub the
    # diff calls so the mechanical pre-check passes on the first attempt and
    # the agent is constructed exactly once.
    with (
        patch(
            "clo.workflow.executors.create_patch_proposer_agent",
            side_effect=_fake_create_patch_proposer_agent,
        ),
        patch("clo.workflow.executors.get_diff_stat", return_value=[]),
        patch("clo.workflow.executors.get_diff_text", return_value=""),
    ):
        asyncio.run(patch_proposer_executor._original_func(repair_msg, ctx))  # type: ignore[attr-defined]

    # The proposer received exactly one composite provider on the only Check
    # attempt; drive it to capture what gets pushed into context.instructions.
    assert len(seen_providers) == 1
    composite = seen_providers[0]

    asyncio.run(
        composite.before_run(
            agent=MagicMock(),
            session=MagicMock(),
            context=fake_session_ctx,
            state={},
        )
    )

    assert fake_session_ctx.instructions is not None
    joined = "\n".join(fake_session_ctx.instructions)
    assert repair_direction in joined, (
        f"repair_direction text not found in proposer prompt context. Saw:\n{joined}"
    )
    assert "REPAIR MODE" in joined
