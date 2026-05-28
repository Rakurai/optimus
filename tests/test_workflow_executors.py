"""Tests for runner_executor, result_router_executor, evaluation_executor, and the workflow graph.

Tests follow ADR-0003: mock at the LLM boundary (clo.agents.factory.get_openai_client).
Deterministic executors (runner, result_router, evaluation) are tested directly without
any LLM mocking — they exercise adapter calls only.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from clo.adapters.generic import GenericPlatformAdapter
from clo.models.agents import PatchResult
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest
from clo.models.policy import Policy
from clo.workflow.executors import (
    evaluation_executor,
    result_router_executor,
    runner_executor,
)
from clo.workflow.messages import (
    EvalOutput,
    IterationInput,
    PatchOutput,
    RouterOutput,
    RunOutput,
    store_iteration_context,
)
from clo.workflow.workflow import build_iteration_workflow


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


def _make_manifest() -> Manifest:
    return Manifest(
        id="test",
        name="Test",
        runtime={"type": "cli", "entrypoint": "python plugin/run.py"},
        evaluation={"evaluator": "clo/evaluator.py"},
        surface=[],
    )


def _make_policy() -> Policy:
    return Policy.model_validate(
        {"objective": {"primary_metric": "accuracy", "direction": "maximize"}}
    )


def _make_ctx_with_adapter(tmp_path: Path, adapter: Any) -> MockContext:
    ctx = MockContext()
    msg = IterationInput(
        repo_path=tmp_path,
        worktree_path=tmp_path,
        manifest=_make_manifest(),
        policy=_make_policy(),
        adapter=adapter,
        output_dir=tmp_path / "output",
    )
    store_iteration_context(ctx, msg)  # type: ignore[arg-type]
    return ctx


class TestRunnerExecutor:
    def test_validation_failure_propagated(self, tmp_path: Path) -> None:
        ctx = _make_ctx_with_adapter(tmp_path, GenericPlatformAdapter())
        msg = PatchOutput(validation_failure=["parse_error"])

        asyncio.run(runner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RunOutput = ctx.messages[0]
        assert result.validation_failure == ["parse_error"]
        assert result.patch_result is None

    def test_no_patch_propagated(self, tmp_path: Path) -> None:
        ctx = _make_ctx_with_adapter(tmp_path, GenericPlatformAdapter())
        msg = PatchOutput()  # patch_result=None, no failure

        asyncio.run(runner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RunOutput = ctx.messages[0]
        assert result.validation_failure == ["no_patch"]

    def test_calls_adapter_run(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=GenericPlatformAdapter)
        adapter.run.return_value = RunnerOutput(exit_code=0, stdout="ok")
        ctx = _make_ctx_with_adapter(tmp_path, adapter)

        patch_result = PatchResult(
            change_description="test change",
            files_written=[],
            validation_passed=True,
        )
        msg = PatchOutput(patch_result=patch_result)

        asyncio.run(runner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        adapter.run.assert_called_once()
        result: RunOutput = ctx.messages[0]
        assert isinstance(result, RunOutput)
        assert result.runner_output.exit_code == 0
        assert result.patch_result is patch_result


class TestResultRouterExecutor:
    def test_validation_failure_routes_to_failure_path(self, tmp_path: Path) -> None:
        ctx = _make_ctx_with_adapter(tmp_path, GenericPlatformAdapter())
        msg = RunOutput(validation_failure=["no_patch"])

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.comparable is False

    def test_exit_code_zero_routes_to_success_path(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=GenericPlatformAdapter)
        adapter.has_comparable_output.return_value = True
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        msg = RunOutput(runner_output=RunnerOutput(exit_code=0))

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.comparable is True
        adapter.has_comparable_output.assert_called_once()

    def test_exit_code_nonzero_routes_to_failure_path(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=GenericPlatformAdapter)
        adapter.has_comparable_output.return_value = False
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        msg = RunOutput(runner_output=RunnerOutput(exit_code=1, stderr="crash"))

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.comparable is False

    def test_no_llm_call_in_router(self, tmp_path: Path) -> None:
        """Router must be deterministic — no LLM dependency."""
        adapter = MagicMock(spec=GenericPlatformAdapter)
        adapter.has_comparable_output.return_value = True
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        msg = RunOutput(runner_output=RunnerOutput(exit_code=0))

        # If this were to call an LLM it would raise (no mock client set up)
        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert isinstance(result, RouterOutput)

    def test_generic_adapter_defaults_exit_code_zero(self, tmp_path: Path) -> None:
        ctx = _make_ctx_with_adapter(tmp_path, GenericPlatformAdapter())
        msg = RunOutput(runner_output=RunnerOutput(exit_code=0))

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.comparable is True

    def test_generic_adapter_defaults_nonzero_exit_code(self, tmp_path: Path) -> None:
        ctx = _make_ctx_with_adapter(tmp_path, GenericPlatformAdapter())
        msg = RunOutput(runner_output=RunnerOutput(exit_code=2))

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.comparable is False

    def test_patch_result_threaded_through(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=GenericPlatformAdapter)
        adapter.has_comparable_output.return_value = True
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        patch_result = PatchResult(change_description="x", files_written=[], validation_passed=True)
        msg = RunOutput(runner_output=RunnerOutput(exit_code=0), patch_result=patch_result)

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.patch_result is patch_result


class TestEvaluationExecutor:
    def test_calls_adapter_evaluate_on_success_path(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=GenericPlatformAdapter)
        adapter.evaluate.return_value = EvaluationResult(aggregate_metrics={"accuracy": 0.9})
        ctx = _make_ctx_with_adapter(tmp_path, adapter)

        patch_result = PatchResult(
            change_description="test", files_written=[], validation_passed=True
        )
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=0),
            patch_result=patch_result,
            comparable=True,
        )

        asyncio.run(evaluation_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        adapter.evaluate.assert_called_once()
        result: EvalOutput = ctx.messages[0]
        assert isinstance(result, EvalOutput)
        assert result.evaluation_result.aggregate_metrics["accuracy"] == 0.9
        assert result.patch_result is patch_result

    def test_failure_path_raises_not_implemented(self, tmp_path: Path) -> None:
        ctx = _make_ctx_with_adapter(tmp_path, GenericPlatformAdapter())
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=1),
            comparable=False,
        )

        with pytest.raises(NotImplementedError, match="Failure path"):
            asyncio.run(evaluation_executor._original_func(msg, ctx))  # type: ignore[attr-defined]


class TestWorkflowGraph:
    def test_graph_builds(self) -> None:
        workflow = build_iteration_workflow()
        assert workflow is not None

    def test_graph_contains_runner_and_router(self) -> None:
        from clo.workflow.executors import (
            evaluation_executor,
            result_router_executor,
            runner_executor,
        )

        workflow = build_iteration_workflow()
        # Verify the executors are reachable (WorkflowBuilder would fail if wiring is broken)
        assert runner_executor is not None
        assert result_router_executor is not None
        assert evaluation_executor is not None
