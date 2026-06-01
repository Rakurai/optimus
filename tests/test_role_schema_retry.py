"""Per-role schema-retry-with-Feedback dispatch tests (PRD #17 Slice 2).

These tests parametrize across the four non-proposer LLM roles
(``experiment_planner``, ``success_evaluator``, ``failure_evaluator``,
``memory_summarizer``) and verify the same retry-burnout shape:

* A single :class:`StructuredOutputError` is folded into a Feedback retry
  whose validation-error text reaches the next attempt.
* Persistent errors burn out the schema-retry loop and dispatch the
  role-specific :class:`RoleMalformedPayload` envelope (or, for
  ``memory_summarizer``, fall back to the deterministic update).

Tests mock at the LLM boundary (``clo.agents.factory.get_openai_client``)
following ADR-0003. Each role owns its own malformed-reason discriminator;
the proposer role owns its own loop and is exercised in
``test_agents.py::TestProposerRoleCheckStage``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.messages import (
    AbandonSignal,
    EvalOutput,
    FailureEvalOutput,
    IterationInput,
    IterationOutput,
    RouterOutput,
    SuccessEvalOutput,
    store_iteration_context,
)
from clo.models.abandon_envelope import RoleMalformedPayload, RoleMalformedReason
from clo.models.agents import (
    ExperimentPlan,
    FailureAnalysis,
    MemoryUpdate,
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
    success_evaluator_executor,
)


@dataclass
class _MockContext:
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


def _make_iteration_input(tmp_path: Path) -> IterationInput:
    manifest = Manifest(
        id="test-plugin",
        name="Test Plugin",
        runtime={"type": "cli", "entrypoint": "python plugin/run.py"},
        evaluation={"evaluator": "clo/evaluator.py"},
        surface=[],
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
        baseline_ref="abc123",
    )


def _agent_with_responses(*responses: Any) -> MagicMock:
    """Build a mocked OpenAI client whose ``agent.run`` returns the given
    responses in order. Each entry is a ``MagicMock`` whose ``.value`` is
    either a parsed object (success) or ``None`` (mapped to
    :class:`StructuredOutputError` by ``classified_run``)."""
    agent = MagicMock()
    idx = {"i": 0}

    async def driver(*_a: Any, **_kw: Any) -> Any:
        i = idx["i"]
        idx["i"] += 1
        return responses[i]

    agent.run = driver
    client = MagicMock()
    client.as_agent.return_value = agent
    return client


def _malformed_response() -> MagicMock:
    """Mock an agent.run() return whose .value is None (empty content)."""
    response = MagicMock()
    response.value = None
    response.text = ""
    return response


def _ok_response(parsed: Any) -> MagicMock:
    response = MagicMock()
    response.value = parsed
    response.text = ""
    return response


# ---------------------------------------------------------------------------
# Single-error → recovery
# ---------------------------------------------------------------------------


class TestSingleSchemaErrorRecovers:
    """One malformed response, the next attempt succeeds — every role yields
    its happy-path output and never reaches AbandonSignal."""

    def test_planner_recovers(self, tmp_path: Path) -> None:
        msg = _make_iteration_input(tmp_path)
        ctx = _MockContext()
        canned = ExperimentPlan(hypothesis="recovered hypothesis")
        client = _agent_with_responses(_malformed_response(), _ok_response(canned))

        with patch("clo.agents.factory.get_openai_client", return_value=client):
            asyncio.run(experiment_planner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        from clo.messages import PlanResult

        result = ctx.messages[0]
        assert isinstance(result, PlanResult)
        assert result.experiment_plan.hypothesis == "recovered hypothesis"
        # Two LLM calls — one malformed, one ok.
        assert client.as_agent.call_count == 2

    def test_success_evaluator_recovers(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        msg = EvalOutput(
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
            proposer_result=ProposerResult(rationale="x"),
        )
        ctx = _MockContext()
        store_iteration_context(ctx, inp)  # type: ignore[arg-type]

        canned = SuccessAnalysis(lesson="recovered", success_summary="ok")
        client = _agent_with_responses(_malformed_response(), _ok_response(canned))

        with patch("clo.agents.factory.get_openai_client", return_value=client):
            asyncio.run(success_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, SuccessEvalOutput)
        assert result.success_analysis.lesson == "recovered"
        assert client.as_agent.call_count == 2

    def test_failure_evaluator_recovers(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=1),
            proposer_result=ProposerResult(rationale="x"),
            comparable=False,
        )
        ctx = _MockContext()
        store_iteration_context(ctx, inp)  # type: ignore[arg-type]
        ctx.set_state("repair_attempts", 0)
        ctx.set_state("failure_evaluator.repair_history", [])
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))

        canned = FailureAnalysis(
            diagnosis="recovered", repair_target="revise", revise_direction="try-other"
        )
        client = _agent_with_responses(_malformed_response(), _ok_response(canned))

        with patch("clo.agents.factory.get_openai_client", return_value=client):
            asyncio.run(failure_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result = ctx.messages[0]
        assert isinstance(result, FailureEvalOutput)
        assert result.failure_analysis.diagnosis == "recovered"
        assert client.as_agent.call_count == 2


# ---------------------------------------------------------------------------
# Persistent errors → burnout dispatches RoleMalformedPayload
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("executor_factory", "build_message", "expected_reason"),
    [
        pytest.param(
            "experiment_planner_executor",
            "input",
            "planner_malformed",
            id="planner",
        ),
        pytest.param(
            "success_evaluator_executor",
            "eval_output",
            "success_evaluator_malformed",
            id="success_evaluator",
        ),
        pytest.param(
            "failure_evaluator_executor",
            "router_output",
            "failure_evaluator_malformed",
            id="failure_evaluator",
        ),
    ],
)
def test_persistent_malformed_emits_role_specific_envelope(
    tmp_path: Path,
    executor_factory: str,
    build_message: str,
    expected_reason: RoleMalformedReason,
) -> None:
    """A non-proposer role that never produces parseable output for the full
    schema_retry_cap budget dispatches an AbandonSignal whose envelope's
    ``reason`` matches the role."""
    inp = _make_iteration_input(tmp_path)
    inp.policy.stop_conditions.schema_retry_cap = 2

    if build_message == "input":
        msg: Any = inp
        ctx = _MockContext()
    elif build_message == "eval_output":
        msg = EvalOutput(
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
            proposer_result=ProposerResult(rationale="x"),
        )
        ctx = _MockContext()
        store_iteration_context(ctx, inp)  # type: ignore[arg-type]
    else:
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=1),
            proposer_result=ProposerResult(rationale="x"),
            comparable=False,
        )
        ctx = _MockContext()
        store_iteration_context(ctx, inp)  # type: ignore[arg-type]
        ctx.set_state("repair_attempts", 0)
        ctx.set_state("failure_evaluator.repair_history", [])
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="x"))

    # Three malformed responses cover cap=2 (3 attempts total).
    client = _agent_with_responses(
        _malformed_response(),
        _malformed_response(),
        _malformed_response(),
    )

    executors = {
        "experiment_planner_executor": experiment_planner_executor,
        "success_evaluator_executor": success_evaluator_executor,
        "failure_evaluator_executor": failure_evaluator_executor,
    }
    executor = executors[executor_factory]

    with patch("clo.agents.factory.get_openai_client", return_value=client):
        asyncio.run(executor._original_func(msg, ctx))  # type: ignore[attr-defined]

    result = ctx.messages[0]
    assert isinstance(result, AbandonSignal)
    assert isinstance(result.envelope, RoleMalformedPayload)
    assert result.envelope.reason == expected_reason
    # cap=2 → 2 retries logged on the envelope.
    assert result.envelope.retry_count == 2
    assert client.as_agent.call_count == 3


# ---------------------------------------------------------------------------
# memory_summarizer: schema-burnout falls back, does NOT abandon
# ---------------------------------------------------------------------------


class TestMemorySummarizerSchemaBurnoutFallsBack:
    """Memory summarization is the iteration's tail step — the experiment
    record is already decided. A schema-retry burnout there must fall back
    to the deterministic update rather than dispatching an AbandonSignal."""

    def test_persistent_malformed_uses_deterministic_fallback(self, tmp_path: Path) -> None:
        inp = _make_iteration_input(tmp_path)
        inp.policy.stop_conditions.schema_retry_cap = 1
        msg = SuccessEvalOutput(
            success_analysis=SuccessAnalysis(lesson="x", success_summary="y"),
            proposer_result=ProposerResult(rationale="prompt change"),
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
        )
        ctx = _MockContext()
        store_iteration_context(ctx, inp)  # type: ignore[arg-type]
        ctx.set_state("repair_attempts", 0)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="prompt change"))

        # cap=1 → 2 attempts; both malformed.
        client = _agent_with_responses(_malformed_response(), _malformed_response())

        with patch("clo.agents.factory.get_openai_client", return_value=client):
            asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        # The summarizer falls back to the deterministic update and yields a
        # normal IterationOutput — no AbandonSignal.
        assert ctx.outputs, "memory_summarizer must yield an IterationOutput"
        output = ctx.outputs[0]
        assert isinstance(output, IterationOutput)
        assert output.kind == "committed"
        assert output.experiment_record is not None
        assert output.memory_update is not None
        # Deterministic fallback titles success records as "Successful: ...".
        assert any(l.title.startswith("Successful:") for l in output.memory_update.lessons)

    def test_recovers_on_retry(self, tmp_path: Path) -> None:
        """A single malformed response is folded into a retry; the next
        attempt's MemoryUpdate is used as-is."""
        inp = _make_iteration_input(tmp_path)
        msg = SuccessEvalOutput(
            success_analysis=SuccessAnalysis(lesson="x", success_summary="y"),
            proposer_result=ProposerResult(rationale="ok"),
            evaluation_result=EvaluationResult(aggregate_metrics={"f1": 0.9}),
        )
        ctx = _MockContext()
        store_iteration_context(ctx, inp)  # type: ignore[arg-type]
        ctx.set_state("repair_attempts", 0)
        ctx.set_state("experiment_plan", ExperimentPlan(hypothesis="ok"))

        from clo.models.agents import Lesson

        recovered = MemoryUpdate(lessons=[Lesson(title="Recovered", body="ok")])
        client = _agent_with_responses(_malformed_response(), _ok_response(recovered))

        with patch("clo.agents.factory.get_openai_client", return_value=client):
            asyncio.run(memory_summarizer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        output = ctx.outputs[0]
        assert isinstance(output, IterationOutput)
        assert output.memory_update is not None
        assert any(l.title == "Recovered" for l in output.memory_update.lessons)
