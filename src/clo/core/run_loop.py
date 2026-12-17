from __future__ import annotations

import asyncio
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel
from pydantic import Field as PydField

from clo.adapters.base import PlatformAdapter
from clo.core.abandon_envelope import AbandonedEnvelope, abandon_stage, release_envelope
from clo.core.audit import AuditLog
from clo.core.conversation import TurnFailed
from clo.core.endpoint import Endpoint, choose_endpoint
from clo.core.experiment_history import (
    derive_baseline,
    derive_best_experiment,
    derive_measured_parent,
    derive_stall_count,
)
from clo.core.git_ops import (
    DirtySurfaceError,
    baseline_worktree_name,
    branch_exists,
    cleanup_orphaned_worktrees,
    commit_abandoned,
    commit_baseline,
    commit_experiment,
    dirty_surface_paths,
    discard_run_worktrees,
    experiment_branch_name,
    generate_run_id,
    get_branch_tip,
    get_experiment_log,
    get_head_sha,
    get_raw_experiment_commits,
    resolve_commit,
    snapshot_surface,
    starting_tree_commit,
    worktree_context,
)
from clo.core.goal_evaluator import GoalEvaluator, MetricTrajectoryEvaluator, target_reached
from clo.core.iteration import AgentStop, run_conversation_iteration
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
from clo.models.evaluation import EvaluationResult, ExecutionConfig
from clo.models.experiment import (
    BaselineRecord,
    CompletionReason,
    ExperimentRecord,
    RunState,
    RunStatus,
)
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


class ConversationHalt(BaseModel):
    """Typed signal that an experimenter turn ended without a structured reply.

    Attached to :attr:`RunResult.halt`. A halt does not consume an abandoned-iteration slot.
    ``halt_kind`` is ``"unclassified"`` until the conversation's endings are classified.
    """

    kind: Literal["conversation"] = "conversation"
    halt_kind: Literal["unclassified"] = "unclassified"
    subtype: str
    is_error: bool
    message: str


HaltSignal = Annotated[
    TransientHalt | RoleHalt | ObserverHalt | ConversationHalt, PydField(discriminator="kind")
]


def build_record(
    terminal: IterationTerminal,
    *,
    run_id: str,
    experiment_id: str,
    primary_metric: str,
    primary_before: float | None,
    baseline_metrics: dict[str, float],
    measured_parent: str | None = None,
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
        envelope = release_envelope(terminal.envelope)
        return ExperimentRecord(
            run_id=run_id,
            experiment_id=experiment_id,
            outcome="abandoned",
            hypothesis="",
            change_description="",
            abandon_reason=envelope.reason,
            abandon_envelope=envelope,
            abandon_stage=abandon_stage(envelope.reason),
            measured_parent=measured_parent,
            primary_metric=primary_metric,
            primary_before=primary_before,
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
            constraints=dict(terminal.evaluation_result.constraints),
            evidence_ref=terminal.evaluation_result.evidence_ref,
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
    # Typed reason the run ended (issue #54). ``None`` only for the
    # not-yet-terminated / aborted-before-loop cases (e.g. secrets or
    # baseline failure, which predate the taxonomy).
    completion_reason: CompletionReason | None = None


@dataclass
class RunConfig:
    plugin_ctx: PluginContext
    adapter: PlatformAdapter
    run_id: str | None = None
    json_output: bool = False
    # Meta-layer graceful-abort seam (PRD #50 D5). When set, the run loop
    # checks ``is_set()`` at the top of each iteration and, if signalled,
    # returns with ``completion_reason=abandoned_externally``. v1 callers
    # leave it ``None``.
    cancel_event: asyncio.Event | None = None
    # Meta-layer terminal-semantics selector (PRD #50 D4). The future
    # meta-layer reads this to dispatch "maximize and stop on plateau" vs
    # "discover" vs "verify"; v1 ignores it entirely.
    intent: str | None = None
    # Meta-layer fork point (PRD #50 F4). The future meta-layer sets this to
    # branch a chain from an arbitrary prior experiment commit (reserved
    # ``CLO-Forked-From`` trailer). v1 ignores it and always branches from
    # HEAD.
    parent_ref: str | None = None
    # Revision whose surface the new run starts from; ``None`` means ``HEAD``. Applies to a
    # new run only.
    from_rev: str | None = None
    # Policy file the run's criteria came from, when not ``clo/policy.yaml``. Its bytes are
    # snapshotted into the baseline commit. Applies to a new run only.
    policy_path: Path | None = None
    # Transitional switch: ``"conversation"`` runs each iteration as one experimenter
    # conversation (``core/iteration.py``); ``"workflow"`` is the old workflow graph.
    iteration: Literal["workflow", "conversation"] = "workflow"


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
    goal_evaluator: GoalEvaluator | None = None,
) -> RunResult:
    return asyncio.run(
        _optimize_async(
            config,
            iteration_observers=iteration_observers,
            goal_evaluator=goal_evaluator,
        )
    )


def _resolve_baseline(
    config: RunConfig,
    run_id: str,
    branch: str,
    plugin_env: dict[str, str],
    progress: ProgressEmitter,
) -> tuple[BaselineRecord | None, EvaluationResult] | RunResult:
    """Read the run branch's baseline record, or measure and record it on a new branch.

    Returns an aborted :class:`RunResult` when the branch has no baseline
    record or the fresh measurement yields no metrics; nothing is committed
    in either case.
    """
    repo_path = config.plugin_ctx.paths.root
    manifest = config.plugin_ctx.manifest
    policy = config.plugin_ctx.policy
    if policy is None:
        raise ValueError("RunConfig requires a PluginContext with policy loaded")
    primary_metric = policy.objective.primary_metric

    if branch_exists(branch, cwd=repo_path):
        recorded = derive_baseline(get_raw_experiment_commits(branch, cwd=repo_path))
        if recorded is None:
            return RunResult(
                run_id=run_id,
                status=RunStatus.aborted,
                stop_reason=(
                    f"Run {run_id!r} has a branch without a recorded baseline measurement; "
                    "it cannot be continued. Use a new run id."
                ),
            )
        return recorded, EvaluationResult(
            aggregate_metrics=recorded.metrics,
            constraints=recorded.constraints,
            evidence_ref=recorded.evidence_ref,
        )

    adapter = config.adapter
    discard_run_worktrees(repo_path, run_id)
    head = get_head_sha(cwd=repo_path)
    from_sha = resolve_commit(config.from_rev or "HEAD", cwd=repo_path)
    if from_sha is None:
        raise ValueError(f"Revision {config.from_rev!r} names no commit")
    start, _ = starting_tree_commit(manifest.surface, rev=from_sha, parent=head, cwd=repo_path)
    with worktree_context(repo_path, start, baseline_worktree_name(run_id)) as worktree:
        worktree_policy = worktree / "clo" / "policy.yaml"
        if config.policy_path is not None:
            exec_policy = config.policy_path
        elif worktree_policy.exists():
            exec_policy = worktree_policy
        else:
            exec_policy = config.plugin_ctx.paths.policy
        exec_config = ExecutionConfig(
            policy_path=exec_policy,
            trace_dir=worktree / "clo" / "traces",
            output_dir=repo_path / "clo" / "output" / run_id / "baseline",
            env=plugin_env,
        )
        runner_output = adapter.run(worktree, manifest, exec_config)
        baseline_eval = adapter.evaluate(runner_output, worktree, manifest)
    progress.emit(
        ProgressEvent(
            run_id=run_id,
            phase="baseline",
            message=f"Baseline evaluation: metrics={baseline_eval.aggregate_metrics}",
        )
    )
    if not baseline_eval.aggregate_metrics:
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason="Baseline evaluation returned no metrics",
        )
    commit_baseline(
        run_id=run_id,
        primary_metric=primary_metric,
        metrics=baseline_eval.aggregate_metrics,
        constraints=baseline_eval.constraints,
        evidence_ref=baseline_eval.evidence_ref,
        start=start,
        parent=head,
        from_sha=from_sha,
        policy_path=config.policy_path or config.plugin_ctx.paths.policy,
        policy_snapshot_as="clo/policy.yaml",
        branch=branch,
        cwd=repo_path,
    )
    return derive_baseline(get_raw_experiment_commits(branch, cwd=repo_path)), baseline_eval


def _discard_uncommitted_output(run_output: Path, history: Sequence[ExperimentRecord]) -> None:
    """Remove ``exp-*`` output directories of ``run_output`` that no recorded experiment names."""
    if not run_output.is_dir():
        return
    recorded = {r.experiment_id for r in history}
    for entry in run_output.glob("exp-*"):
        if entry.is_dir() and entry.name not in recorded:
            shutil.rmtree(entry, ignore_errors=True)


async def _optimize_async(
    config: RunConfig,
    *,
    iteration_observers: Sequence[IterationObserver] = (),
    goal_evaluator: GoalEvaluator | None = None,
) -> RunResult:
    evaluator = goal_evaluator if goal_evaluator is not None else MetricTrajectoryEvaluator()
    run_id = config.run_id or generate_run_id()
    manifest = config.plugin_ctx.manifest
    policy = config.plugin_ctx.policy
    if policy is None:
        raise ValueError("RunConfig requires a PluginContext with policy loaded")
    repo_path = config.plugin_ctx.paths.root
    adapter = config.adapter

    dirty = dirty_surface_paths(manifest.surface, cwd=repo_path)
    if dirty:
        raise DirtySurfaceError(dirty)

    endpoint: Endpoint | None = None
    audit: AuditLog | None = None
    if config.iteration == "conversation":
        endpoint = choose_endpoint("experimenter", policy.optimizer)
        audit = AuditLog(repo_path, run_id)

    progress = ProgressEmitter(json_mode=config.json_output)

    try:
        secrets = load_secrets(manifest)
    except SecretsError as e:
        return RunResult(run_id=run_id, status=RunStatus.aborted, stop_reason=str(e))

    plugin_env = scope_secrets_for_plugin(secrets, manifest)

    branch = experiment_branch_name(run_id)
    primary_metric = policy.objective.primary_metric

    progress.emit(
        ProgressEvent(
            run_id=run_id,
            phase="start",
            message=f"Starting optimization: primary_metric={primary_metric}",
        )
    )

    output_base = repo_path / "clo" / "output"
    resolved = _resolve_baseline(config, run_id, branch, plugin_env, progress)
    if isinstance(resolved, RunResult):
        return resolved
    baseline, baseline_eval = resolved

    discard_run_worktrees(repo_path, run_id)
    cleanup_orphaned_worktrees(repo_path, active_run_id=run_id)

    history = get_experiment_log(branch, cwd=repo_path)
    _discard_uncommitted_output(output_base / run_id, history)
    best_experiment = derive_best_experiment(history, policy) if history else None
    experiment_count = sum(1 for r in history if r.outcome != "abandoned")
    abandoned_count = sum(1 for r in history if r.outcome == "abandoned")
    stop_reason: str | None = None
    # Typed reason the loop terminated (issue #54). Set alongside every
    # ``break`` / mid-loop return; threaded into the final RunResult.
    completion_reason: CompletionReason | None = None
    # Set when an IterationObserver raised (PRD #50 F1); collapses the two
    # commit-path firings into a single post-loop halt return so the loop
    # stays within one return statement for the observer seam.
    observer_halt_msg: str | None = None
    # Set when the run stops on an infrastructure failure the loop cannot recover from.
    abort_message: str | None = None
    turn_failure: TurnFailed | None = None
    # ADR-0008: the prior iteration's terminal is threaded into the next
    # iteration via ``IterationInput.prior_terminal``. The planner's
    # dynamic-prompt builder renders it inline as a "Previous iteration
    # outcome" section for orientation.
    prior_terminal: IterationTerminal | None = None

    while True:
        # Meta-layer graceful abort (PRD #50 D5): checked before any work so a
        # cancelled direction stops cleanly with whatever has already landed.
        if config.cancel_event is not None and config.cancel_event.is_set():
            stop_reason = "Aborted externally via cancel_event"
            completion_reason = CompletionReason.abandoned_externally
            progress.emit(
                ProgressEvent(run_id=run_id, phase="stop", message=f"Stopped: {stop_reason}")
            )
            break

        reason = evaluator.check(history, policy, best_experiment)
        if reason is not None:
            stop_reason = _describe_completion(reason, policy, history, best_experiment)
            completion_reason = reason
            progress.emit(
                ProgressEvent(run_id=run_id, phase="stop", message=f"Stopped: {stop_reason}")
            )
            break

        exp_id = f"exp-{experiment_count + abandoned_count + 1:03d}"
        parent = derive_measured_parent(history, baseline)
        # The iteration starts from the measured parent's tree, so an infeasible result is never
        # carried forward. Before any parent is known it starts from the branch tip.
        baseline_ref = parent[0] if parent is not None else get_branch_tip(branch, cwd=repo_path)

        try:
            with worktree_context(repo_path, baseline_ref, f"wt-{run_id}-{exp_id}") as worktree:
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

                if endpoint is not None and audit is not None:
                    conversation_result = await run_conversation_iteration(
                        iteration_input, endpoint=endpoint, audit=audit
                    )
                    if isinstance(conversation_result, AgentStop):
                        stop_reason = "agent_stop"
                        completion_reason = CompletionReason.converged
                        progress.emit(
                            ProgressEvent(
                                run_id=run_id, phase="stop", message=f"Stopped: {stop_reason}"
                            )
                        )
                        shutil.rmtree(output_base / run_id / exp_id, ignore_errors=True)
                        break
                    terminal: IterationTerminal | None = conversation_result
                else:
                    terminal = await run_iteration(iteration_input)
                if isinstance(terminal, SuccessEvalOutput):
                    # The evaluated tree must still be the worktree's tree
                    # (ADR-0012): re-snapshot before teardown and compare.
                    final_tree = snapshot_surface(
                        worktree, manifest.surface, parent=baseline_ref
                    )
                    if final_tree != terminal.surface_tree:
                        abort_message = (
                            f"Infrastructure failure: the surface of {exp_id} changed after it "
                            "was evaluated, so the evaluated tree cannot be recorded"
                        )
                        break
        except (KeyboardInterrupt, asyncio.CancelledError):
            # An interrupt discards the attempt: the worktree is already gone
            # (``worktree_context``); remove its output and let the interrupt pass.
            shutil.rmtree(output_base / run_id / exp_id, ignore_errors=True)
            raise
        except TransientCallError as exc:
            # Transient infrastructure failure — halt the chain without
            # consuming an abandoned-iteration slot (PRD #17 Slice 1). The
            # CLI dispatches on the typed ``halt`` field — never on
            # ``stop_reason`` text — and exits with code 2.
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
                completion_reason=CompletionReason.halted,
            )
        except TurnFailed as exc:
            # An experimenter turn ended without a structured reply: halt without consuming an
            # abandoned-iteration slot; nothing is recorded for this iteration.
            shutil.rmtree(output_base / run_id / exp_id, ignore_errors=True)
            turn_failure = exc
            abort_message = str(exc)
            break
        except _RoleHaltExc as exc:
            # A Role with ``schema_burnout="halt"`` (today: the planner)
            # could not produce parseable structured output across its
            # retry budget. Symmetric with the transient-halt path —
            # exits with code 2 and a typed payload, never consumes an
            # abandoned-iteration slot (ADR-0009).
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
                completion_reason=CompletionReason.halted,
            )

        if terminal is None:
            stop_reason = "Workflow produced no output"
            completion_reason = CompletionReason.halted
            break

        # Track this terminal so the next iteration's planner sees it as
        # ``prior_terminal`` — rendered inline as a "Previous iteration
        # outcome" section in the planner's dynamic prompt (ADR-0008).
        prior_terminal = terminal

        plan = terminal.plan
        if plan.stop_recommendation:
            # The planner judged further work unproductive — a convergence
            # signal from the agent rather than a budget/error stop.
            stop_reason = plan.stop_reason or "Agent recommended stop"
            completion_reason = CompletionReason.converged
            break

        output_subpath = f"{run_id}/{exp_id}"

        measured_parent = parent[0] if parent is not None else None
        primary_before = parent[1] if parent is not None else None

        try:
            record = build_record(
                terminal,
                run_id=run_id,
                experiment_id=exp_id,
                primary_metric=primary_metric,
                primary_before=primary_before,
                baseline_metrics=baseline_eval.aggregate_metrics,
                measured_parent=measured_parent,
            )
        except (TypeError, ValueError) as exc:
            stop_reason = str(exc)
            completion_reason = CompletionReason.halted
            break

        if isinstance(terminal, AbandonSignal):
            # Marker commit; abandoned iterations do not consume max_iterations.
            # The envelope is the single source of truth for the reason — its
            # discriminator drives the CLO-Abandoned trailer and the progress
            # log, so workflow and run-loop can never drift on the spelling.
            released = record.abandon_envelope
            if released is None:
                raise ValueError("Abandoned record carried no envelope")
            abandon_reason = released.reason
            sha = commit_abandoned(
                run_id=run_id,
                experiment_id=exp_id,
                envelope=released,
                measured_parent=measured_parent,
                primary_metric=primary_metric,
                primary_before=primary_before,
                output_subpath=output_subpath,
                branch=branch,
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
                    message=(
                        f"{exp_id} abandoned ({abandon_reason}); abandoned_count={abandoned_count}"
                    ),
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
            constraints=record.constraints,
            evidence_ref=record.evidence_ref,
            lesson=record.lesson,
            output_subpath=output_subpath,
            branch=branch,
            tree=terminal.surface_tree if isinstance(terminal, SuccessEvalOutput) else None,
            cwd=repo_path,
        )
        record.commit_sha = sha
        record.output_subpath = output_subpath
        history.append(record)

        best_experiment = derive_best_experiment(history, policy)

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

    if observer_halt_msg is not None or abort_message is not None:
        # An IterationObserver raised after a commit landed (PRD #50 F1): halt
        # the chain, since the next planning call cannot proceed with stale
        # meta-layer state (same exit-code-2 posture as a transient halt). Or
        # the evaluated surface changed after evaluation (ADR-0012): abort with
        # nothing recorded for that experiment.
        halt: HaltSignal | None = None
        if observer_halt_msg is not None:
            abort_message = f"Iteration observer failed: {observer_halt_msg}"
            halt = ObserverHalt(message=observer_halt_msg)
        elif turn_failure is not None:
            halt = ConversationHalt(
                subtype=turn_failure.subtype,
                is_error=turn_failure.is_error,
                message=str(turn_failure),
            )
        progress.emit(ProgressEvent(run_id=run_id, phase="halt", message=str(abort_message)))
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason=str(abort_message),
            total_experiments=experiment_count,
            best_experiment=best_experiment,
            best_metrics=best_experiment.metrics_after if best_experiment else {},
            experiments=history,
            halt=halt,
            completion_reason=CompletionReason.halted,
        )

    return RunResult(
        run_id=run_id,
        status=RunStatus.completed,
        stop_reason=stop_reason or "",
        total_experiments=experiment_count,
        best_experiment=best_experiment,
        best_metrics=best_experiment.metrics_after if best_experiment else {},
        experiments=history,
        completion_reason=completion_reason,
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


def _describe_completion(
    reason: CompletionReason,
    policy: Policy,
    history: list[ExperimentRecord],
    best_experiment: ExperimentRecord | None,
) -> str:
    """Render the operator-facing ``stop_reason`` for a goal-evaluator verdict.

    The typed :class:`CompletionReason` is the machine-routable signal; this
    string is the human-readable companion preserved on ``RunResult`` for
    ``clo status`` / logs. It reconstructs which specific condition fired so
    the text matches the pre-evaluator phrasing (existing CLI assertions and
    operator habits depend on e.g. ``max_iterations reached (3)``).
    """
    sc = policy.stop_conditions

    if reason is CompletionReason.budget_exhausted:
        experiment_count = sum(1 for r in history if r.outcome != "abandoned")
        if sc.max_iterations and experiment_count >= sc.max_iterations:
            return f"max_iterations reached ({sc.max_iterations})"
        return f"max_abandoned_iterations reached ({sc.max_abandoned_iterations})"

    if reason is CompletionReason.converged:
        if target_reached(policy, best_experiment):
            return f"target_score reached ({sc.target_score})"
        return f"no_improvement_after reached ({sc.no_improvement_after} consecutive)"

    return reason.value
