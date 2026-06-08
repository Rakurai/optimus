from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel
from pydantic import Field as PydField

from clo.adapters.base import PlatformAdapter
from clo.core.abandon_envelope import AbandonedEnvelope
from clo.core.experiment_history import derive_best_experiment, derive_stall_count
from clo.core.git_ops import (
    add_and_commit,
    branch_exists,
    checkout_branch,
    cleanup_orphaned_worktrees,
    commit_abandoned,
    commit_experiment,
    create_branch,
    current_branch,
    experiment_branch_name,
    generate_run_id,
    get_experiment_log,
    get_head_sha,
    worktree_context,
)
from clo.core.plugin_context import PluginContext
from clo.core.progress import ProgressEmitter, ProgressEvent
from clo.core.role_spec import RoleHalt as _RoleHaltExc
from clo.core.secrets import SecretsError, load_secrets, scope_secrets_for_plugin
from clo.llm import TransientCallError
from clo.messages import (
    AbandonSignal,
    FailureEvalOutput,
    IterationCommitted,
    IterationInput,
    IterationObserver,
    IterationTerminal,
    SuccessEvalOutput,
    iteration_context_from_input,
)
from clo.models.evaluation import ExecutionConfig
from clo.models.experiment import ExperimentRecord, RunState, RunStatus
from clo.models.policy import Policy
from clo.workflow.workflow import run_iteration


class TransientHalt(BaseModel):
    """Typed signal that the chain stopped on transient-retry exhaustion.

    Attached to ``RunResult.halt`` so the CLI seam can dispatch on type
    rather than string-matching ``stop_reason`` (PRD #17 user story #11).
    The ``message`` is the underlying transient-error text, surfaced as
    structured stderr by ``optimize_cmd``.
    """

    kind: Literal["transient"] = "transient"
    message: str


class RoleHalt(BaseModel):
    """Typed signal that a Role's schema burnout halted the chain (ADR-0009).

    Symmetric with :class:`TransientHalt` — attached to
    :attr:`RunResult.halt` so the CLI dispatches on the discriminated
    union without string-matching ``stop_reason``. Surfaced when a
    :class:`~clo.core.role_spec.RoleHalt` exception escapes the workflow
    boundary; today the only Role with ``schema_burnout="halt"`` is
    :data:`~clo.workflow.role_specs.PLANNER_SPEC`.

    A halt does **not** consume a ``max_abandoned_iterations`` slot —
    the budget covers recoverable model-output quality failures only,
    never a Role with no upstream correction signal.
    """

    kind: Literal["role"] = "role"
    role: str
    envelope: AbandonedEnvelope


class ObserverHalt(BaseModel):
    """Typed signal that an :class:`IterationObserver` raised, halting the chain.

    Symmetric with :class:`TransientHalt` and :class:`RoleHalt` — attached
    to :attr:`RunResult.halt` so the CLI dispatches on the discriminated
    union without string-matching ``stop_reason``. The observer seam
    (PRD #50 F1) fires synchronously after each commit; if it raises, the
    chain cannot proceed (the next planning call would see stale meta-layer
    state), so we surface the failure as a halt rather than an abandoned
    slot. Exits with code 2, same path as a transient halt.
    """

    kind: Literal["observer"] = "observer"
    message: str


HaltSignal = Annotated[TransientHalt | RoleHalt | ObserverHalt, PydField(discriminator="kind")]


def build_record(
    terminal: IterationTerminal,
    *,
    run_id: str,
    experiment_id: str,
    primary_metric: str,
    primary_before: float | None,
    baseline_metrics: dict[str, float],
) -> ExperimentRecord:
    """Construct an :class:`ExperimentRecord` from a workflow terminal (ADR-0010).

    Pure function: no git I/O, no commit. The caller stamps ``commit_sha``
    and ``output_subpath`` after committing. Pattern-matches on the three
    terminal types — :class:`SuccessEvalOutput`,
    :class:`FailureEvalOutput`, :class:`AbandonSignal` — so the workflow's
    discriminated-union output contract directly drives record shape
    without an intermediate state-bag handoff.
    """
    plan = terminal.plan

    if isinstance(terminal, AbandonSignal):
        envelope = terminal.envelope
        return ExperimentRecord(
            run_id=run_id,
            experiment_id=experiment_id,
            outcome="abandoned",
            hypothesis="",
            change_description="",
            abandon_reason=envelope.reason,
            abandon_envelope=envelope,
        )

    proposer = terminal.proposer_result
    if proposer is None:
        raise ValueError("Success / failure terminal carried no proposer result")

    if isinstance(terminal, SuccessEvalOutput):
        return ExperimentRecord(
            run_id=run_id,
            experiment_id=experiment_id,
            outcome="success",
            hypothesis=plan.hypothesis,
            change_description=proposer.rationale,
            lesson=terminal.success_analysis.lesson,
            primary_metric=primary_metric,
            primary_before=primary_before,
            primary_after=terminal.evaluation_result.aggregate_metrics.get(primary_metric),
            metrics_before=baseline_metrics,
            metrics_after=terminal.evaluation_result.aggregate_metrics,
        )

    if isinstance(terminal, FailureEvalOutput):
        return ExperimentRecord(
            run_id=run_id,
            experiment_id=experiment_id,
            outcome="revise",
            hypothesis=plan.hypothesis,
            change_description=proposer.rationale,
            lesson="",
            primary_metric=primary_metric,
            primary_before=primary_before,
            primary_after=None,
            metrics_before=baseline_metrics,
            metrics_after={},
        )

    raise TypeError(f"Unknown terminal type: {type(terminal).__name__}")


class RunResult(BaseModel):
    run_id: str
    status: RunStatus
    stop_reason: str = ""
    total_experiments: int = 0
    best_experiment: ExperimentRecord | None = None
    best_metrics: dict[str, float] = PydField(default_factory=dict)
    experiments: list[ExperimentRecord] = PydField(default_factory=list)
    halt: HaltSignal | None = None


@dataclass
class RunConfig:
    plugin_ctx: PluginContext
    adapter: PlatformAdapter
    run_id: str | None = None
    json_output: bool = False


def _fire_iteration_observers(
    observers: Sequence[IterationObserver],
    event: IterationCommitted,
) -> str | None:
    """Fire each observer synchronously, in order (PRD #50 F1).

    Returns ``None`` on success, or the exception text of the first
    observer that raised. The caller turns a non-``None`` return into an
    :class:`ObserverHalt` on ``RunResult.halt`` — a raising observer halts
    the chain rather than abandoning the iteration, because the next
    planning call would otherwise proceed with stale meta-layer state.
    """
    for observer in observers:
        try:
            observer.on_iteration_committed(event)
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}"
    return None


def optimize(
    config: RunConfig,
    *,
    iteration_observers: Sequence[IterationObserver] = (),
) -> RunResult:
    return asyncio.run(_optimize_async(config, iteration_observers=iteration_observers))


async def _optimize_async(
    config: RunConfig,
    *,
    iteration_observers: Sequence[IterationObserver] = (),
) -> RunResult:
    run_id = config.run_id or generate_run_id()
    manifest = config.plugin_ctx.manifest
    policy = config.plugin_ctx.policy
    if policy is None:
        raise ValueError("RunConfig requires a PluginContext with policy loaded")
    repo_path = config.plugin_ctx.paths.root
    adapter = config.adapter

    progress = ProgressEmitter(json_mode=config.json_output)

    try:
        secrets = load_secrets(manifest)
    except SecretsError as e:
        return RunResult(run_id=run_id, status=RunStatus.aborted, stop_reason=str(e))

    plugin_env = scope_secrets_for_plugin(secrets, manifest)

    branch = experiment_branch_name(run_id)
    original_branch = current_branch(cwd=repo_path)

    if not branch_exists(branch, cwd=repo_path):
        create_branch(branch, cwd=repo_path)
        if config.plugin_ctx.paths.policy.exists():
            add_and_commit(
                f"clo: start run {run_id}",
                cwd=repo_path,
                paths=[str(config.plugin_ctx.paths.policy)],
            )
    else:
        checkout_branch(branch, cwd=repo_path)

    progress.emit(
        ProgressEvent(
            run_id=run_id,
            phase="start",
            message=f"Starting optimization: primary_metric={policy.objective.primary_metric}",
        )
    )

    output_base = repo_path / "clo" / "output"
    exec_config = ExecutionConfig(
        policy_path=config.plugin_ctx.paths.policy,
        trace_dir=config.plugin_ctx.paths.trace_dir,
        output_dir=output_base / run_id / "baseline",
        env=plugin_env,
    )
    runner_output = adapter.run(repo_path, manifest, exec_config)
    baseline_eval = adapter.evaluate(runner_output, repo_path, manifest)
    baseline_has_metrics = bool(baseline_eval.aggregate_metrics)

    progress.emit(
        ProgressEvent(
            run_id=run_id,
            phase="baseline",
            message=f"Baseline evaluation: metrics={baseline_eval.aggregate_metrics}",
        )
    )

    if not baseline_has_metrics:
        checkout_branch(original_branch, cwd=repo_path)
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason="Baseline evaluation returned no metrics",
        )

    cleanup_orphaned_worktrees(repo_path, active_run_id=run_id)

    history = get_experiment_log(branch, cwd=repo_path)
    best_experiment = derive_best_experiment(history, policy) if history else None
    experiment_count = sum(1 for r in history if r.outcome != "abandoned")
    abandoned_count = sum(1 for r in history if r.outcome == "abandoned")
    stall_count = derive_stall_count(history, policy) if history else 0
    stop_reason: str | None = None
    # Set when an IterationObserver raised (PRD #50 F1); collapses the two
    # commit-path firings into a single post-loop halt return so the loop
    # stays within one return statement for the observer seam.
    observer_halt_msg: str | None = None
    # ADR-0008: the prior iteration's terminal is threaded into the next
    # iteration via ``IterationInput.prior_terminal``. The planner's
    # dynamic-prompt builder renders it inline as a "Previous iteration
    # outcome" section for orientation.
    prior_terminal: IterationTerminal | None = None

    while True:
        stop_reason = _check_stop_conditions(policy, experiment_count, abandoned_count, stall_count)
        if stop_reason:
            progress.emit(
                ProgressEvent(run_id=run_id, phase="stop", message=f"Stopped: {stop_reason}")
            )
            break

        exp_id = f"exp-{experiment_count + abandoned_count + 1:03d}"
        baseline_ref = get_head_sha(cwd=repo_path)

        try:
            with worktree_context(repo_path, branch, f"wt-{run_id}-{exp_id}") as worktree:
                iteration_input = IterationInput(
                    repo_path=repo_path,
                    worktree_path=worktree,
                    manifest=manifest,
                    policy=policy,
                    adapter=adapter,
                    history=history,
                    best_metrics=best_experiment.metrics_after if best_experiment else {},
                    baseline_eval=baseline_eval,
                    run_id=run_id,
                    experiment_id=exp_id,
                    baseline_ref=baseline_ref,
                    output_dir=output_base / run_id / exp_id,
                    prior_terminal=prior_terminal,
                )

                terminal = await run_iteration(iteration_input)
        except TransientCallError as exc:
            # Transient infrastructure failure — halt the chain without
            # consuming an abandoned-iteration slot (PRD #17 Slice 1). The
            # CLI dispatches on the typed ``halt`` field — never on
            # ``stop_reason`` text — and exits with code 2.
            checkout_branch(original_branch, cwd=repo_path)
            progress.emit(
                ProgressEvent(
                    run_id=run_id,
                    phase="halt",
                    message=f"Transient LLM failure: {exc}",
                )
            )
            return RunResult(
                run_id=run_id,
                status=RunStatus.aborted,
                stop_reason=str(exc),
                total_experiments=experiment_count,
                best_experiment=best_experiment,
                best_metrics=best_experiment.metrics_after if best_experiment else {},
                experiments=history,
                halt=TransientHalt(message=str(exc)),
            )
        except _RoleHaltExc as exc:
            # A Role with ``schema_burnout="halt"`` (today: the planner)
            # could not produce parseable structured output across its
            # retry budget. Symmetric with the transient-halt path —
            # exits with code 2 and a typed payload, never consumes an
            # abandoned-iteration slot (ADR-0009).
            checkout_branch(original_branch, cwd=repo_path)
            progress.emit(
                ProgressEvent(
                    run_id=run_id,
                    phase="halt",
                    message=f"Role {exc.role!r} produced no parseable output",
                )
            )
            return RunResult(
                run_id=run_id,
                status=RunStatus.aborted,
                stop_reason=(f"Role {exc.role!r} could not produce valid structured output"),
                total_experiments=experiment_count,
                best_experiment=best_experiment,
                best_metrics=best_experiment.metrics_after if best_experiment else {},
                experiments=history,
                halt=RoleHalt(role=exc.role, envelope=exc.envelope),
            )

        if terminal is None:
            stop_reason = "Workflow produced no output"
            break

        # Track this terminal so the next iteration's planner pre-step
        # (ADR-0008) sees it as ``prior_terminal``. Memory writes happen
        # inside the next planner runner invocation.
        prior_terminal = terminal

        plan = terminal.plan
        if plan.stop_recommendation:
            stop_reason = plan.stop_reason or "Agent recommended stop"
            break

        output_subpath = f"{run_id}/{exp_id}"
        primary_metric = policy.objective.primary_metric

        primary_before = (
            best_experiment.metrics_after.get(primary_metric) if best_experiment else None
        ) or baseline_eval.aggregate_metrics.get(primary_metric)

        try:
            record = build_record(
                terminal,
                run_id=run_id,
                experiment_id=exp_id,
                primary_metric=primary_metric,
                primary_before=primary_before,
                baseline_metrics=baseline_eval.aggregate_metrics,
            )
        except (TypeError, ValueError) as exc:
            stop_reason = str(exc)
            break

        if isinstance(terminal, AbandonSignal):
            # Marker commit; abandoned iterations do not consume max_iterations.
            # The envelope is the single source of truth for the reason — its
            # discriminator drives the CLO-Abandoned trailer and the progress
            # log, so workflow and run-loop can never drift on the spelling.
            envelope = terminal.envelope
            reason = envelope.reason
            sha = commit_abandoned(
                run_id=run_id,
                experiment_id=exp_id,
                envelope=envelope,
                output_subpath=output_subpath,
                cwd=repo_path,
            )
            abandoned_count += 1
            record.commit_sha = sha
            record.output_subpath = output_subpath
            history.append(record)
            progress.emit(
                ProgressEvent(
                    run_id=run_id,
                    phase="abandoned",
                    message=(f"{exp_id} abandoned ({reason}); abandoned_count={abandoned_count}"),
                )
            )
            observer_halt_msg = _fire_iteration_observers(
                iteration_observers,
                IterationCommitted(
                    commit_ref=sha,
                    record=record,
                    terminal=terminal,
                    context=iteration_context_from_input(iteration_input),
                ),
            )
            if observer_halt_msg is not None:
                break
            continue

        experiment_count += 1

        sha = commit_experiment(
            run_id=run_id,
            experiment_id=exp_id,
            outcome=record.outcome,
            hypothesis=record.hypothesis,
            change_description=record.change_description,
            primary_metric=record.primary_metric,
            primary_before=record.primary_before,
            primary_after=record.primary_after,
            metrics_before=record.metrics_before,
            metrics_after=record.metrics_after,
            lesson=record.lesson,
            output_subpath=output_subpath,
            cwd=repo_path,
        )
        record.commit_sha = sha
        record.output_subpath = output_subpath
        history.append(record)

        best_experiment = derive_best_experiment(history, policy)
        stall_count = derive_stall_count(history, policy)

        observer_halt_msg = _fire_iteration_observers(
            iteration_observers,
            IterationCommitted(
                commit_ref=sha,
                record=record,
                terminal=terminal,
                context=iteration_context_from_input(iteration_input),
            ),
        )
        if observer_halt_msg is not None:
            break

    checkout_branch(original_branch, cwd=repo_path)

    if observer_halt_msg is not None:
        # An IterationObserver raised after a commit landed (PRD #50 F1).
        # Halt the chain — the next planning call cannot proceed with stale
        # meta-layer state. Same exit-code-2 posture as a transient halt.
        progress.emit(
            ProgressEvent(
                run_id=run_id,
                phase="halt",
                message=f"Iteration observer failed: {observer_halt_msg}",
            )
        )
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason=f"Iteration observer failed: {observer_halt_msg}",
            total_experiments=experiment_count,
            best_experiment=best_experiment,
            best_metrics=best_experiment.metrics_after if best_experiment else {},
            experiments=history,
            halt=ObserverHalt(message=observer_halt_msg),
        )

    return RunResult(
        run_id=run_id,
        status=RunStatus.completed,
        stop_reason=stop_reason or "",
        total_experiments=experiment_count,
        best_experiment=best_experiment,
        best_metrics=best_experiment.metrics_after if best_experiment else {},
        experiments=history,
    )


def derive_run_state(branch: str, policy: Policy, *, cwd: Path) -> RunState:
    history = get_experiment_log(branch, cwd=cwd)
    best = derive_best_experiment(history, policy)
    stall = derive_stall_count(history, policy)

    run_id = history[0].run_id if history else ""
    committed = sum(1 for r in history if r.outcome != "abandoned")
    remaining = (
        policy.stop_conditions.max_iterations - committed
        if policy.stop_conditions.max_iterations
        else None
    )

    return RunState(
        run_id=run_id,
        status=RunStatus.running,
        branch=branch,
        total_experiments=committed,
        best_experiment=best,
        best_metrics=best.metrics_after if best else {},
        iterations_remaining=remaining,
        stall_count=stall,
    )


def _check_stop_conditions(
    policy: Policy,
    experiment_count: int,
    abandoned_count: int,
    stall_count: int,
) -> str | None:
    sc = policy.stop_conditions

    if sc.max_iterations and experiment_count >= sc.max_iterations:
        return f"max_iterations reached ({sc.max_iterations})"

    if sc.max_abandoned_iterations and abandoned_count >= sc.max_abandoned_iterations:
        return f"max_abandoned_iterations reached ({sc.max_abandoned_iterations})"

    if sc.no_improvement_after and stall_count >= sc.no_improvement_after:
        return f"no_improvement_after reached ({sc.no_improvement_after} consecutive)"

    return None
