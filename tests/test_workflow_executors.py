"""Tests for runner_executor, result_router_executor, evaluation_executor, and the workflow graph.

Tests follow ADR-0003: mock at the LLM boundary (clo.role_runner.get_openai_client).
Deterministic executors (runner, result_router, evaluation) are tested directly without
any LLM mocking — they exercise adapter calls only.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import git

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.llm import TransientCallError
from clo.messages import (
    AbandonSignal,
    EvalOutput,
    IterationInput,
    PlanResult,
    ProposerOutput,
    RouterOutput,
    RunOutput,
    SuccessEvalOutput,
    store_iteration_context,
)
from clo.models.abandon_envelope import ProposerCheckBurnoutPayload
from clo.core.git_ops import add_and_commit, get_head_sha
from clo.models.agents import ExperimentPlan, ProposerResult, SuccessAnalysis
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest, SurfaceEntry
from clo.models.policy import Policy
from clo.agents.prompts import build_failure_evaluator_prompt
from clo.workflow.executors import (
    evaluation_executor,
    patch_proposer_executor,
    result_router_executor,
    runner_executor,
    success_evaluator_executor,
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
        # Real ``WorkflowContext.get_state`` returns ``None`` for missing
        # keys; mirror that so executors using the ``ctx.get_state(k) or
        # default`` idiom (e.g. plan threading) don't trip a KeyError in
        # tests that don't pre-populate every slot.
        return self._state.get(key)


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
    def test_no_patch_propagated(self, tmp_path: Path) -> None:
        ctx = _make_ctx_with_adapter(tmp_path, CLISubprocessAdapter())
        # Proposer Role's Check stage passed without producing a patch — runner
        # propagates the empty result downstream.
        msg = ProposerOutput()  # proposer_result=None

        asyncio.run(runner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RunOutput = ctx.messages[0]
        assert result.validation_failure == ["no_patch"]

    def test_calls_adapter_run(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=CLISubprocessAdapter)
        adapter.run.return_value = RunnerOutput(exit_code=0, stdout="ok")
        ctx = _make_ctx_with_adapter(tmp_path, adapter)

        proposer_result = ProposerResult(rationale="test change")
        msg = ProposerOutput(proposer_result=proposer_result)

        asyncio.run(runner_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        adapter.run.assert_called_once()
        result: RunOutput = ctx.messages[0]
        assert isinstance(result, RunOutput)
        assert result.runner_output.exit_code == 0
        assert result.proposer_result is proposer_result


class TestFailureEvaluatorPromptRouting:
    """The failure-evaluator prompt's Runner-output block routes through
    ``adapter.describe_runner_output`` — the executor never reads
    ``RunnerOutput.exit_code`` directly. Without this, every adapter would
    have to fake an exit code into a model that's supposed to be
    platform-agnostic (issue #29)."""

    def _build(self, tmp_path: Path, adapter: Any, runner_output: RunnerOutput | None) -> str:
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        from clo.messages import get_iteration_context

        iteration_ctx = get_iteration_context(ctx)  # type: ignore[arg-type]
        msg = RouterOutput(
            runner_output=runner_output,
            proposer_result=ProposerResult(rationale="r"),
            comparable=False,
        )
        return build_failure_evaluator_prompt(
            msg, iteration_ctx, [], ExperimentPlan(hypothesis="h")
        )

    def test_cli_subprocess_adapter_renders_exit_code(self, tmp_path: Path) -> None:
        prompt = self._build(
            tmp_path,
            CLISubprocessAdapter(),
            RunnerOutput(exit_code=137, stdout="boot", stderr="OOM"),
        )
        assert "exit_code: 137" in prompt
        assert "boot" in prompt
        assert "OOM" in prompt

    def test_custom_adapter_can_omit_exit_code(self, tmp_path: Path) -> None:
        """An adapter whose RunnerOutput has no meaningful exit_code can
        describe its run without surfacing one."""

        class _PlatformAdapter(CLISubprocessAdapter):
            def describe_runner_output(self, output: RunnerOutput) -> str:
                return "  status: failed (no comparable replicas)"

        prompt = self._build(tmp_path, _PlatformAdapter(), RunnerOutput(exit_code=42))
        assert "exit_code" not in prompt
        assert "42" not in prompt
        assert "no comparable replicas" in prompt

    def test_missing_runner_output_renders_placeholder(self, tmp_path: Path) -> None:
        prompt = self._build(tmp_path, CLISubprocessAdapter(), None)
        assert "(no runner output)" in prompt


class TestPriorTerminalRendering:
    """The planner receives the prior iteration's outcome inline in its
    dynamic prompt (ADR-0008) rather than via a memory-file projection. The
    rendering must vary by terminal type and be empty on the first iteration."""

    def test_none_renders_empty(self) -> None:
        from clo.agents.prompts import format_prior_terminal

        assert format_prior_terminal(None) == ""

    def test_success_terminal_renders_lesson(self) -> None:
        from clo.agents.prompts import format_prior_terminal
        from clo.messages import SuccessEvalOutput
        from clo.models.agents import SuccessAnalysis

        terminal = SuccessEvalOutput(
            success_analysis=SuccessAnalysis(
                lesson="Directives lifted field_f1.",
                success_summary="field_f1 +0.03",
            ),
            plan=ExperimentPlan(hypothesis="Add extraction directives"),
        )
        section = format_prior_terminal(terminal)
        assert "SUCCESS" in section
        assert "Add extraction directives" in section
        assert "Directives lifted field_f1." in section

    def test_revise_terminal_renders_diagnosis(self) -> None:
        from clo.agents.prompts import format_prior_terminal
        from clo.messages import FailureEvalOutput
        from clo.models.agents import FailureAnalysis

        terminal = FailureEvalOutput(
            failure_analysis=FailureAnalysis(
                diagnosis="Schema drift broke parsing.",
                repair_target="revise",
                revise_direction="Try a different field set.",
            ),
            plan=ExperimentPlan(hypothesis="Reorder fields"),
        )
        section = format_prior_terminal(terminal)
        assert "REVISE" in section
        assert "Schema drift broke parsing." in section
        assert "Try a different field set." in section

    def test_abandon_terminal_renders_reason(self) -> None:
        from clo.agents.prompts import format_prior_terminal
        from clo.messages import AbandonSignal
        from clo.models.abandon_envelope import ProposerCheckBurnoutPayload

        terminal = AbandonSignal(
            envelope=ProposerCheckBurnoutPayload(llm_prose="Patch never cleared the critic."),
            plan=ExperimentPlan(hypothesis="Rewrite the prompt"),
        )
        section = format_prior_terminal(terminal)
        assert "ABANDONED" in section
        assert "proposer_check_burnout" in section
        assert "Patch never cleared the critic." in section


class TestResultRouterExecutor:
    def test_validation_failure_routes_to_failure_path(self, tmp_path: Path) -> None:
        ctx = _make_ctx_with_adapter(tmp_path, CLISubprocessAdapter())
        msg = RunOutput(validation_failure=["no_patch"])

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.comparable is False

    def test_exit_code_zero_routes_to_success_path(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=CLISubprocessAdapter)
        adapter.has_comparable_output.return_value = True
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        msg = RunOutput(runner_output=RunnerOutput(exit_code=0))

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.comparable is True
        adapter.has_comparable_output.assert_called_once()

    def test_exit_code_nonzero_routes_to_failure_path(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=CLISubprocessAdapter)
        adapter.has_comparable_output.return_value = False
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        msg = RunOutput(runner_output=RunnerOutput(exit_code=1, stderr="crash"))

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.comparable is False

    def test_no_llm_call_in_router(self, tmp_path: Path) -> None:
        """Router must be deterministic — no LLM dependency."""
        adapter = MagicMock(spec=CLISubprocessAdapter)
        adapter.has_comparable_output.return_value = True
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        msg = RunOutput(runner_output=RunnerOutput(exit_code=0))

        # If this were to call an LLM it would raise (no mock client set up)
        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert isinstance(result, RouterOutput)

    def test_cli_subprocess_adapter_defaults_exit_code_zero(self, tmp_path: Path) -> None:
        ctx = _make_ctx_with_adapter(tmp_path, CLISubprocessAdapter())
        msg = RunOutput(runner_output=RunnerOutput(exit_code=0))

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.comparable is True

    def test_cli_subprocess_adapter_defaults_nonzero_exit_code(self, tmp_path: Path) -> None:
        ctx = _make_ctx_with_adapter(tmp_path, CLISubprocessAdapter())
        msg = RunOutput(runner_output=RunnerOutput(exit_code=2))

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.comparable is False

    def test_proposer_result_threaded_through(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=CLISubprocessAdapter)
        adapter.has_comparable_output.return_value = True
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        proposer_result = ProposerResult(rationale="x")
        msg = RunOutput(runner_output=RunnerOutput(exit_code=0), proposer_result=proposer_result)

        asyncio.run(result_router_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: RouterOutput = ctx.messages[0]
        assert result.proposer_result is proposer_result


class TestEvaluationExecutor:
    def test_calls_adapter_evaluate_on_success_path(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=CLISubprocessAdapter)
        adapter.evaluate.return_value = EvaluationResult(aggregate_metrics={"accuracy": 0.9})
        ctx = _make_ctx_with_adapter(tmp_path, adapter)

        proposer_result = ProposerResult(rationale="test")
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=0),
            proposer_result=proposer_result,
            comparable=True,
        )

        asyncio.run(evaluation_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        adapter.evaluate.assert_called_once()
        result: EvalOutput = ctx.messages[0]
        assert isinstance(result, EvalOutput)
        assert result.evaluation_result.aggregate_metrics["accuracy"] == 0.9
        assert result.proposer_result is proposer_result


def _edit_add_delete_worktree(repo: Path) -> tuple[str, list[SurfaceEntry]]:
    """Seed ``plugin/`` with a.md and b.md, then edit a, delete b and add c."""
    (repo / "plugin").mkdir()
    (repo / "plugin" / "a.md").write_text("a\n")
    (repo / "plugin" / "b.md").write_text("b\n")
    add_and_commit("surface", cwd=repo)
    baseline = get_head_sha(cwd=repo)
    (repo / "plugin" / "a.md").write_text("edited\n")
    (repo / "plugin" / "b.md").unlink()
    (repo / "plugin" / "c.md").write_text("new\n")
    (repo / "stray.txt").write_text("not surface\n")
    return baseline, [SurfaceEntry(id="p", kind="prompt", path="plugin", directory=True)]


def _independent_tree(repo: Path, baseline: str) -> str:
    """Build the expected tree with a scratch index, without ``snapshot_surface``."""
    scratch = repo / ".git" / "expected-index"
    g = git.Repo(repo).git
    with g.custom_environment(GIT_INDEX_FILE=str(scratch)):
        g.read_tree(baseline)
        g.rm("-r", "--cached", "-q", "--", "plugin")
        g.add("-A", "--", "plugin")
        return str(g.write_tree()).strip()


def _ctx_with_baseline(
    repo: Path, git_manifest: Manifest, baseline_ref: str, adapter: object
) -> MockContext:
    ctx = MockContext()
    msg = IterationInput(
        repo_path=repo,
        worktree_path=repo,
        manifest=git_manifest,
        policy=_make_policy(),
        adapter=adapter,
        output_dir=repo / "output",
        baseline_ref=baseline_ref,
    )
    store_iteration_context(ctx, msg)  # type: ignore[arg-type]
    return ctx


class TestEvaluatedSnapshot:
    def test_evaluation_emits_tree_of_edit_addition_and_deletion(self, git_repo: Path) -> None:
        baseline, surface = _edit_add_delete_worktree(git_repo)
        manifest = _make_manifest().model_copy(update={"surface": surface})
        adapter = MagicMock(spec=CLISubprocessAdapter)
        adapter.evaluate.return_value = EvaluationResult(aggregate_metrics={"accuracy": 0.9})
        ctx = _ctx_with_baseline(git_repo, manifest, baseline, adapter)
        msg = RouterOutput(
            runner_output=RunnerOutput(exit_code=0),
            proposer_result=ProposerResult(rationale="x"),
            comparable=True,
        )

        asyncio.run(evaluation_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        result: EvalOutput = ctx.messages[0]
        assert result.surface_tree == _independent_tree(git_repo, baseline)
        listing = git.Repo(git_repo).git.ls_tree("-r", "--name-only", result.surface_tree)
        files = set(listing.splitlines())
        assert files == {"README.md", "plugin/a.md", "plugin/c.md"}

    def test_evaluation_without_baseline_ref_emits_none(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=CLISubprocessAdapter)
        adapter.evaluate.return_value = EvaluationResult(aggregate_metrics={"accuracy": 0.9})
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        msg = RouterOutput(runner_output=RunnerOutput(exit_code=0), comparable=True)

        asyncio.run(evaluation_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        assert ctx.messages[0].surface_tree is None

    def test_success_evaluator_carries_tree_to_terminal(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=CLISubprocessAdapter)
        adapter.context_provider.return_value = None
        adapter.post_process.side_effect = lambda _role, _ctx, emit: emit
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        msg = EvalOutput(surface_tree="a" * 40)
        analysis = SuccessAnalysis(lesson="l", success_summary="s")

        with patch("clo.workflow.executors.drive_role", AsyncMock(return_value=analysis)):
            asyncio.run(success_evaluator_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        terminal = ctx.outputs[0]
        assert isinstance(terminal, SuccessEvalOutput)
        assert terminal.surface_tree == "a" * 40

    def test_absent_tree_stays_none_on_terminal(self, tmp_path: Path) -> None:
        adapter = MagicMock(spec=CLISubprocessAdapter)
        adapter.context_provider.return_value = None
        adapter.post_process.side_effect = lambda _role, _ctx, emit: emit
        ctx = _make_ctx_with_adapter(tmp_path, adapter)
        analysis = SuccessAnalysis(lesson="l", success_summary="s")

        with patch("clo.workflow.executors.drive_role", AsyncMock(return_value=analysis)):
            asyncio.run(success_evaluator_executor._original_func(EvalOutput(), ctx))  # type: ignore[attr-defined]

        assert ctx.outputs[0].surface_tree is None


class _CriticFlakyAdapter(CLISubprocessAdapter):
    """Custom adapter whose proposer-critic raises ``TransientCallError``.

    Models the PRD #17 Slice 3 contract: a transient infrastructure failure
    inside the *adapter's* critic LLM should be folded into Feedback, not
    halt the chain. The mechanical pre-check is delegated to the test's
    own ``_mechanical_precheck`` patch — this adapter only needs to raise
    on every ``proposer_check`` call to drive the loop to burnout.
    """

    def __init__(self, *, exc_message: str = "critic boom") -> None:
        super().__init__()
        self._exc_message = exc_message
        self.call_count = 0

    def proposer_check(  # type: ignore[override]
        self,
        _diff_text: str,
        _ctx: Any,
        _plan: Any,
        _prior_failed_attempts: int,
    ) -> str | None:
        self.call_count += 1
        raise TransientCallError(self._exc_message)


class TestProposerCriticTransientExemption:
    """PRD #17 Slice 3: a transient failure in ``adapter.proposer_check``
    must become Feedback prose for the proposer's next attempt rather than
    propagating up and halting the chain. The proposer agent's own
    transient errors (Slice 1 path) are unaffected — see test_run_loop's
    ``test_transient_planner_failure_halts_chain`` for that side.
    """

    def test_critic_transient_becomes_feedback_then_burns_out(self, tmp_path: Path) -> None:
        adapter = _CriticFlakyAdapter()

        manifest = Manifest(
            id="test",
            name="Test",
            runtime={"type": "cli", "entrypoint": "python plugin/run.py"},
            evaluation={"evaluator": "clo/evaluator.py"},
            surface=[],
        )
        policy = Policy.model_validate(
            {
                "objective": {"primary_metric": "f1", "direction": "maximize"},
                "stop_conditions": {"proposer_check_retry_cap": 2},
            }
        )

        ctx = MockContext()
        iteration_input = IterationInput(
            repo_path=tmp_path,
            worktree_path=tmp_path,
            manifest=manifest,
            policy=policy,
            adapter=adapter,
            output_dir=tmp_path / "output",
        )
        store_iteration_context(ctx, iteration_input)  # type: ignore[arg-type]

        plan = ExperimentPlan(hypothesis="add edge case handling")
        msg = PlanResult(experiment_plan=plan)

        # Proposer LLM always succeeds — the only failure on the path is
        # the critic. Mock at the LLM boundary per ADR-0003.
        proposer_response = MagicMock()
        proposer_response.value = ProposerResult(rationale="patched")
        proposer_response.text = ""

        proposer_agent = MagicMock()

        async def _agent_run(*_a: Any, **_kw: Any) -> Any:
            return proposer_response

        proposer_agent.run = _agent_run
        client = MagicMock()
        client.as_agent.return_value = proposer_agent

        # The mechanical pre-check reads the worktree via git; bypass it so
        # the loop reaches ``adapter.proposer_check`` deterministically. The
        # mechanical seam is exercised in ``test_role_loop.py`` /
        # ``test_agents.py::TestProposerRoleCheckStage``.
        with (
            patch("clo.role_runner.get_openai_client", return_value=client),
            patch("clo.workflow.executors._mechanical_precheck", return_value=[]),
            patch("clo.workflow.executors.get_diff_text", return_value=""),
        ):
            asyncio.run(patch_proposer_executor._original_func(msg, ctx))  # type: ignore[attr-defined]

        # Burnout is dispatched as ``ProposerCheckBurnoutPayload`` (NOT a
        # chain-halting exception, NOT a ``RoleMalformedPayload``). The
        # critic's transient failure is the model-quality bucket: the
        # proposer kept producing patches the critic could not advise on.
        assert ctx.outputs, "executor must yield an abandon terminal"
        signal = ctx.outputs[0]
        assert isinstance(signal, AbandonSignal)
        assert isinstance(signal.envelope, ProposerCheckBurnoutPayload)

        # The Feedback prose must mention both that the critic flaked and
        # the underlying error so the operator can read the iteration's
        # memory entry and tell critic-flake from genuine model-quality
        # objections.
        assert "transient LLM failure" in signal.envelope.llm_prose
        assert "critic boom" in signal.envelope.llm_prose

        # cap=2 → 3 proposer attempts; the critic was called every time.
        assert adapter.call_count == 3
        assert signal.envelope.proposer_attempts == 3

    def test_critic_transient_not_misclassified_as_schema_burnout(self, tmp_path: Path) -> None:
        """Defensive: a critic ``TransientCallError`` must dispatch as
        ``ProposerCheckBurnoutPayload`` (operator-facing model-quality bucket),
        never as ``RoleMalformedPayload``. The schema-burnout shape is
        reserved for unparseable proposer output (PRD #17 Slice 2)."""
        from clo.models.abandon_envelope import RoleMalformedPayload

        adapter = _CriticFlakyAdapter(exc_message="rate limited")

        manifest = Manifest(
            id="test",
            name="Test",
            runtime={"type": "cli", "entrypoint": "python plugin/run.py"},
            evaluation={"evaluator": "clo/evaluator.py"},
            surface=[],
        )
        policy = Policy.model_validate(
            {
                "objective": {"primary_metric": "f1", "direction": "maximize"},
                "stop_conditions": {"proposer_check_retry_cap": 0},
            }
        )

        ctx = MockContext()
        iteration_input = IterationInput(
            repo_path=tmp_path,
            worktree_path=tmp_path,
            manifest=manifest,
            policy=policy,
            adapter=adapter,
            output_dir=tmp_path / "output",
        )
        store_iteration_context(ctx, iteration_input)  # type: ignore[arg-type]

        plan = ExperimentPlan(hypothesis="x")
        proposer_response = MagicMock()
        proposer_response.value = ProposerResult(rationale="ok")
        proposer_response.text = ""

        proposer_agent = MagicMock()

        async def _agent_run(*_a: Any, **_kw: Any) -> Any:
            return proposer_response

        proposer_agent.run = _agent_run
        client = MagicMock()
        client.as_agent.return_value = proposer_agent

        with (
            patch("clo.role_runner.get_openai_client", return_value=client),
            patch("clo.workflow.executors._mechanical_precheck", return_value=[]),
            patch("clo.workflow.executors.get_diff_text", return_value=""),
        ):
            asyncio.run(
                patch_proposer_executor._original_func(  # type: ignore[attr-defined]
                    PlanResult(experiment_plan=plan), ctx
                )
            )

        signal = ctx.outputs[0]
        assert isinstance(signal, AbandonSignal)
        assert not isinstance(signal.envelope, RoleMalformedPayload)
        assert isinstance(signal.envelope, ProposerCheckBurnoutPayload)


class TestWorkflowGraph:
    def test_graph_builds(self) -> None:
        workflow = build_iteration_workflow()
        assert workflow is not None

    def test_graph_contains_key_executors(self) -> None:
        from clo.workflow.executors import (
            evaluation_executor,
            failure_evaluator_executor,
            result_router_executor,
            runner_executor,
            success_evaluator_executor,
        )

        build_iteration_workflow()
        # Verify the executors are reachable (WorkflowBuilder would fail if wiring is broken)
        assert runner_executor is not None
        assert result_router_executor is not None
        assert evaluation_executor is not None
        assert success_evaluator_executor is not None
        assert failure_evaluator_executor is not None
