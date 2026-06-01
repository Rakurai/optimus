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
        "clo.role_runner.get_openai_client",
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

    # Now drive patch_proposer with the loopback RepairRequest and capture
    # the dynamic_prompt the runner receives. Per ADR-0006 the repair
    # provider is resolved framework-side to a plain string before
    # crossing the runner seam, so we assert directly on what
    # ``runner.run_role(...)`` is handed.
    seen_dynamic_prompts: list[str] = []

    class _RecordingRunner:
        supported_harness_aliases: set[str] = set()

        async def run_role(
            self,
            instructions: str,
            dynamic_prompt: str,
            skills: Any,
            response_format: Any,
            ctx: Any,
        ) -> Any:
            seen_dynamic_prompts.append(dynamic_prompt)
            return ProposerResult(rationale="r")

    # Override the cached runner the proposer Role resolves through
    # ``adapter.role_runner`` so we observe what crosses the seam.
    inp.adapter._runner_cache["patch_proposer"] = _RecordingRunner()  # type: ignore[attr-defined]

    # The proposer Role's Check stage runs inline (PRD #16 Slice 4) and
    # reads the worktree diff before invoking ``adapter.proposer_check``.
    # Stub the diff calls so the mechanical pre-check passes on the first
    # attempt and the runner is invoked exactly once.
    with (
        patch("clo.workflow.executors.get_diff_stat", return_value=[]),
        patch("clo.workflow.executors.get_diff_text", return_value=""),
    ):
        asyncio.run(patch_proposer_executor._original_func(repair_msg, ctx))  # type: ignore[attr-defined]

    assert len(seen_dynamic_prompts) == 1, (
        f"expected runner invoked exactly once, saw {len(seen_dynamic_prompts)}"
    )
    prompt_text = seen_dynamic_prompts[0]
    assert repair_direction in prompt_text, (
        f"repair_direction text not found in proposer dynamic prompt. Saw:\n{prompt_text}"
    )
    assert "REPAIR MODE" in prompt_text
