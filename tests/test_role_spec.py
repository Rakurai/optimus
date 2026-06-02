"""Validation invariants and outcome mapping for :class:`RoleSpec` / :func:`drive_role`."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from clo.core.role_spec import RoleHalt, drive_role
from clo.messages import AbandonSignal
from clo.models.abandon_envelope import (
    ProposerCheckBurnoutPayload,
    RoleMalformedPayload,
)
from clo.models.role_spec import RoleSpec


class _DummyOutput(BaseModel):
    value: str = "ok"


def _spec(**overrides: Any) -> RoleSpec:
    """Construct a minimally-valid RoleSpec; overrides win."""
    base: dict[str, Any] = dict(
        role="experiment_planner",
        instructions_builder=lambda role, ctx: "instr",
        skills_builder=lambda ctx: [],
        prompt_builder=lambda role, msg, ctx: "prompt",
        output_builder=lambda value, ctx: value,
        response_format=_DummyOutput,
        trigger="go",
        malformed_reason="planner_malformed",
        schema_burnout="halt",
        checks=(),
        check_burnout_envelope=None,
        fallback_factory=None,
        feedback_formatter=None,
    )
    base.update(overrides)
    return RoleSpec(**base)


# ---------------------------------------------------------------------------
# Validation invariants
# ---------------------------------------------------------------------------


class TestRoleSpecValidation:
    def test_minimal_spec_is_valid(self) -> None:
        spec = _spec()
        assert spec.role == "experiment_planner"

    def test_checks_without_envelope_rejected(self) -> None:
        async def _stage(_result: _DummyOutput, _prior: int) -> str | None:
            return None

        with pytest.raises(ValidationError, match="checks"):
            _spec(checks=(_stage,), check_burnout_envelope=None)

    def test_envelope_without_checks_rejected(self) -> None:
        with pytest.raises(ValidationError, match="checks"):
            _spec(checks=(), check_burnout_envelope=lambda b, ctx: None)

    def test_fallback_policy_without_factory_rejected(self) -> None:
        with pytest.raises(ValidationError, match="fallback_factory"):
            _spec(schema_burnout="fallback", fallback_factory=None)

    def test_factory_without_fallback_policy_rejected(self) -> None:
        with pytest.raises(ValidationError, match="fallback_factory"):
            _spec(schema_burnout="abandon", fallback_factory=lambda msg, ctx: _DummyOutput())

    def test_checks_and_envelope_paired(self) -> None:
        async def _stage(_result: _DummyOutput, _prior: int) -> str | None:
            return None

        spec = _spec(
            checks=(_stage,),
            check_burnout_envelope=lambda burnout, ctx: ProposerCheckBurnoutPayload(),
        )
        assert spec.checks

    def test_fallback_policy_paired_with_factory(self) -> None:
        spec = _spec(
            schema_burnout="fallback",
            fallback_factory=lambda msg, ctx: _DummyOutput(value="fallback"),
        )
        assert spec.schema_burnout == "fallback"


# ---------------------------------------------------------------------------
# drive_role outcome mapping
# ---------------------------------------------------------------------------


class _StubRunner:
    """Records each ``run_role`` call and returns / raises canned values."""

    supported_harness_aliases: set[str] = set()

    def __init__(self, returns: list[Any]) -> None:
        # ``returns`` is a list of results (or BaseException instances) the
        # runner yields in order. Each ``run_role`` call pops one — anything
        # left over after the call asserts is a bug in the test.
        self._returns = list(returns)
        self.calls: list[tuple[str, str]] = []

    async def run_role(
        self,
        instructions: str,
        dynamic_prompt: str,
        skills: Any,
        response_format: type[BaseModel],
        ctx: Any,
    ) -> Any:
        self.calls.append((instructions, dynamic_prompt))
        nxt = self._returns.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt


class _StubAdapter:
    """Minimal :class:`PlatformAdapter` stand-in for ``drive_role`` tests."""

    def __init__(self, runner: _StubRunner) -> None:
        self._runner = runner

    def role_runner(self, role: str) -> _StubRunner:
        return self._runner

    def post_process(self, role: str, ctx: Any, agent_output: Any) -> Any:
        return agent_output


def _ctx_with_adapter(adapter: _StubAdapter) -> Any:
    """Build a minimal IterationContext with ``adapter`` and a default policy."""
    from pathlib import Path

    from clo.messages import IterationContext
    from clo.models.evaluation import EvaluationResult
    from clo.models.manifest import Manifest
    from clo.models.policy import ObjectiveConfig, OptimizerConfig, Policy, StopConditions

    policy = Policy(
        objective=ObjectiveConfig(primary_metric="f1"),
        stop_conditions=StopConditions(
            schema_retry_cap=2,
            proposer_check_retry_cap=2,
            transient_retry_cap=2,
        ),
        optimizer=OptimizerConfig(deployment="dummy"),
    )
    manifest = Manifest(id="p", name="x", surface=[])
    return IterationContext(
        repo_path=Path("."),
        worktree_path=Path("."),
        manifest=manifest,
        policy=policy,
        adapter=adapter,
        history=[],
        best_metrics={},
        baseline_eval=EvaluationResult(aggregate_metrics={}),
        lessons="",
        failed_directions="",
        run_id="run-1",
        experiment_id="exp-1",
        baseline_ref="",
        output_dir=None,
    )


class TestDriveRoleOutcomeMapping:
    @pytest.mark.asyncio
    async def test_passed_returns_value(self) -> None:
        runner = _StubRunner(returns=[_DummyOutput(value="ok")])
        ctx = _ctx_with_adapter(_StubAdapter(runner))
        spec = _spec()

        result = await drive_role(spec, msg=None, iteration_ctx=ctx)

        assert isinstance(result, _DummyOutput)
        assert result.value == "ok"

    @pytest.mark.asyncio
    async def test_schema_burnout_halt_raises_role_halt(self) -> None:
        from clo.llm import StructuredOutputError

        # Three malformed responses for schema_retry_cap=2 (3 attempts).
        err = StructuredOutputError("malformed", last_raw_output="garbage")
        runner = _StubRunner(returns=[err])
        ctx = _ctx_with_adapter(_StubAdapter(runner))
        spec = _spec(schema_burnout="halt")

        with pytest.raises(RoleHalt) as excinfo:
            await drive_role(spec, msg=None, iteration_ctx=ctx)

        assert excinfo.value.role == "experiment_planner"
        assert isinstance(excinfo.value.envelope, RoleMalformedPayload)
        assert excinfo.value.envelope.reason == "planner_malformed"
        assert excinfo.value.envelope.last_raw_output == "garbage"

    @pytest.mark.asyncio
    async def test_schema_burnout_abandon_returns_signal(self) -> None:
        from clo.llm import StructuredOutputError

        err = StructuredOutputError("malformed", last_raw_output="garbage")
        runner = _StubRunner(returns=[err])
        ctx = _ctx_with_adapter(_StubAdapter(runner))
        spec = _spec(
            role="success_evaluator",
            malformed_reason="success_evaluator_malformed",
            schema_burnout="abandon",
        )

        result = await drive_role(spec, msg=None, iteration_ctx=ctx)

        assert isinstance(result, AbandonSignal)
        assert isinstance(result.envelope, RoleMalformedPayload)
        assert result.envelope.reason == "success_evaluator_malformed"

    @pytest.mark.asyncio
    async def test_schema_burnout_fallback_uses_factory(self) -> None:
        from clo.llm import StructuredOutputError

        err = StructuredOutputError("malformed", last_raw_output="garbage")
        runner = _StubRunner(returns=[err])
        ctx = _ctx_with_adapter(_StubAdapter(runner))
        sentinel = _DummyOutput(value="fallback")
        spec = _spec(
            role="success_evaluator",
            malformed_reason="success_evaluator_malformed",
            schema_burnout="fallback",
            fallback_factory=lambda msg, ctx: sentinel,
        )

        result = await drive_role(spec, msg=None, iteration_ctx=ctx)

        assert result is sentinel

    @pytest.mark.asyncio
    async def test_check_burnout_returns_signal_with_envelope(self) -> None:
        attempt = 0

        async def _always_objects(_result: _DummyOutput, _prior: int) -> str | None:
            nonlocal attempt
            attempt += 1
            return f"objection {attempt}"

        # Need cap+1 + 1 = retry_cap + 1 (or more) ``run_role`` returns so
        # the loop can make the configured number of attempts before
        # check-burning out. proposer_check_retry_cap=2 → 3 attempts total.
        runner = _StubRunner(
            returns=[
                _DummyOutput(value="a"),
                _DummyOutput(value="b"),
                _DummyOutput(value="c"),
            ]
        )
        ctx = _ctx_with_adapter(_StubAdapter(runner))
        spec = _spec(
            role="patch_proposer",
            malformed_reason="proposer_malformed",
            schema_burnout="abandon",
            checks=(_always_objects,),
            check_burnout_envelope=lambda burnout, ctx: ProposerCheckBurnoutPayload(
                llm_prose=burnout.final_feedback, proposer_attempts=burnout.attempts_used
            ),
        )

        result = await drive_role(spec, msg=None, iteration_ctx=ctx)

        assert isinstance(result, AbandonSignal)
        assert isinstance(result.envelope, ProposerCheckBurnoutPayload)
        assert "objection" in result.envelope.llm_prose
