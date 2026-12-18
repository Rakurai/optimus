from __future__ import annotations

import asyncio
import contextlib
import shutil
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from pydantic import Field as PydField

from clo.adapters.base import DomainPlatform, PlatformAdapter
from clo.adapters.base_adapter import (
    OutputClaimError,
    PlatformFailure,
    claimed_attempts,
    discard_unretained_attempts,
    evaluate_checked,
    platform_call,
    retain_attempt,
    revoke_attempt_claim,
)
from clo.core import domain_search
from clo.core.audit import AuditLog
from clo.core.conversation import HaltKind, TurnFailed
from clo.core.endpoint import Endpoint, choose_endpoint
from clo.core.experiment_history import (
    Comparison,
    derive_baseline,
    derive_best_experiment,
    derive_comparison,
    derive_experiment_log,
    derive_stall_count,
)
from clo.core.git_ops import (
    DirtySurfaceError,
    GitError,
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
    get_experiment_log,
    get_head_sha,
    get_raw_experiment_commits,
    resolve_commit,
    snapshot_surface,
    starting_tree_commit,
    worktree_context,
)
from clo.core.iteration import (
    AbandonSignal,
    AgentStop,
    IterationInput,
    IterationTerminal,
    SuccessEvalOutput,
    run_conversation_iteration,
)
from clo.core.plugin_context import PluginContext
from clo.core.progress import ProgressEmitter, ProgressEvent
from clo.core.secrets import (
    RecipientEnvironments,
    SecretsError,
    check_declarations,
    resolve_environments,
)
from clo.core.stop_check import check_stop, target_reached
from clo.models.evaluation import EvaluationResult, ExecutionConfig
from clo.models.experiment import (
    BaselineRecord,
    CompletionReason,
    ExperimentRecord,
    RunState,
    RunStatus,
    primary_problem,
)
from clo.models.policy import Policy


class ConversationHalt(BaseModel):
    """Typed signal that an experimenter turn failed: no usable reply, or a failed disconnect after one.

    Attached to :attr:`RunResult.halt`. A halt does not consume an abandoned-iteration slot.
    ``halt_kind`` names the classified ending.
    """

    kind: Literal["conversation"] = "conversation"
    halt_kind: HaltKind
    subtype: str
    is_error: bool
    message: str


class IntegrityHalt(BaseModel):
    """Typed signal that the files that entered a measurement differ from the ones to record.

    A halt does not consume an abandoned-iteration slot, and nothing is recorded for it.
    """

    kind: Literal["integrity"] = "integrity"
    message: str


class InfrastructureHalt(BaseModel):
    """Typed signal that the evaluator is broken, so nothing could be scored.

    A halt does not consume an abandoned-iteration slot, and nothing is recorded for it. The
    message is fixed text; it holds no process output and no exception text.
    """

    kind: Literal["infrastructure"] = "infrastructure"
    message: str


def build_record(
    terminal: IterationTerminal,
    *,
    run_id: str,
    experiment_id: str,
    primary_metric: str,
    comparison: Comparison,
) -> ExperimentRecord:
    """Construct an :class:`ExperimentRecord` from an iteration terminal.

    Pure function: no git I/O, no commit. The caller stamps ``commit_sha`` and ``output_subpath``
    after committing. ``comparison`` is the one measurement the experiment is compared with: its
    revision, score and complete metric vector become the record's parent, before and vector.
    """
    primary_before = comparison.primary
    measured_parent = comparison.commit_sha
    if isinstance(terminal, AbandonSignal):
        return ExperimentRecord(
            run_id=run_id,
            experiment_id=experiment_id,
            outcome="abandoned",
            abandon_reason=terminal.reason,
            abandon_attempts=terminal.attempts,
            check_retries=terminal.check_retries,
            repairs=terminal.repairs,
            measured_parent=measured_parent,
            primary_metric=primary_metric,
            primary_before=primary_before,
            evidence_ref=terminal.evidence_ref,
        )
    metrics = terminal.evaluation_result.aggregate_metrics
    return ExperimentRecord(
        run_id=run_id,
        experiment_id=experiment_id,
        outcome="measured",
        hypothesis=terminal.hypothesis,
        lesson=terminal.lesson,
        primary_metric=primary_metric,
        primary_before=primary_before,
        primary_after=metrics.get(primary_metric),
        metrics_before=comparison.metrics,
        metrics_after=metrics,
        check_retries=terminal.check_retries,
        repairs=terminal.repairs,
        measured_parent=measured_parent,
        constraints=dict(terminal.evaluation_result.constraints),
        evidence_ref=terminal.evaluation_result.evidence_ref,
    )


class RunResult(BaseModel):
    run_id: str
    status: RunStatus
    stop_reason: str = ""
    total_experiments: int = 0
    best_experiment: ExperimentRecord | None = None
    best_metrics: dict[str, float] = PydField(default_factory=dict)
    experiments: list[ExperimentRecord] = PydField(default_factory=list)
    halt: ConversationHalt | IntegrityHalt | InfrastructureHalt | None = PydField(
        default=None, discriminator="kind"
    )
    completion_reason: CompletionReason | None = None


@dataclass
class RunConfig:
    plugin_ctx: PluginContext
    adapter: PlatformAdapter
    run_id: str | None = None
    json_output: bool = False
    from_rev: str | None = None
    """Revision whose surface a new run starts from; ``None`` means ``HEAD``."""


def optimize(config: RunConfig) -> RunResult:
    return asyncio.run(_optimize_async(config))


def _measure_baseline(
    config: RunConfig,
    worktree: Path,
    start: str,
    environments: RecipientEnvironments,
    exec_config: ExecutionConfig,
) -> tuple[EvaluationResult | None, list[str]]:
    """Run and score the baseline at ``start``; ``None`` scores mean no comparable output.

    A platform that offers domain preparation prepares the unchanged start version and takes it
    through the shared domain steps, exactly as every candidate is. Whatever keeps it from being
    submitted comes back as the second value with nothing submitted; an outcome that is not known
    raises :class:`PlatformFailure`.
    """
    adapter = config.adapter
    manifest = config.plugin_ctx.manifest
    policy = config.plugin_ctx.policy
    if policy is None:
        raise ValueError("RunConfig requires a PluginContext with policy loaded")
    if isinstance(adapter, DomainPlatform):
        checked = domain_search.check(
            adapter,
            worktree,
            project=config.plugin_ctx.paths.root,
            base=start,
            manifest=manifest,
            policy=policy,
        )
        if checked.context is None:
            return None, checked.objections
        ran = domain_search.run(
            adapter,
            checked.context,
            worktree,
            project=config.plugin_ctx.paths.root,
            manifest=manifest,
            config=exec_config,
        )
        runner_output = None if ran.failed else ran.output
    else:
        runner_output = platform_call(PlatformFailure, "runner", adapter.run, worktree, manifest, exec_config)
    if runner_output is None or not platform_call(
        PlatformFailure, "runner", adapter.has_comparable_output, runner_output
    ):
        return None, []
    evaluated = evaluate_checked(
        adapter,
        runner_output,
        worktree,
        manifest,
        exec_config.model_copy(update={"env": environments.evaluator}),
    )
    return evaluated, []


async def _resolve_baseline(
    config: RunConfig,
    run_id: str,
    branch: str,
    environments: RecipientEnvironments,
    progress: ProgressEmitter,
) -> BaselineRecord | RunResult:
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
        problem = (
            "a branch without a recorded baseline measurement"
            if recorded is None
            else "a recorded baseline without a usable primary score"
            if recorded.primary_score is None
            else None
        )
        if recorded is None or problem is not None:
            return RunResult(
                run_id=run_id,
                status=RunStatus.aborted,
                stop_reason=(
                    f"Run {run_id!r} has {problem}; it cannot be continued. Use a new run id."
                ),
                completion_reason=CompletionReason.run_not_continuable,
            )
        return recorded

    policy_bytes = config.plugin_ctx.policy_bytes
    if policy_bytes is None:
        raise ValueError("RunConfig requires a PluginContext loaded with PluginContext.load")
    run_output = repo_path / "clo" / "output" / run_id
    orphans = discard_run_worktrees(repo_path, run_id)
    _discard_interrupted_output(run_output, run_id, orphans, recorded={"baseline"})
    baseline_dir = run_output / "baseline"
    attempt_id = f"attempt-{max(claimed_attempts(baseline_dir), default=0) + 1:03d}"
    leaf = baseline_dir / attempt_id
    head = get_head_sha(cwd=repo_path)
    from_sha = resolve_commit(config.from_rev or "HEAD", cwd=repo_path)
    if from_sha is None:
        raise ValueError(f"Revision {config.from_rev!r} names no commit")
    start, start_tree = starting_tree_commit(manifest.surface, rev=from_sha, parent=head, cwd=repo_path)
    with tempfile.TemporaryDirectory(prefix="clo-policy-") as snapshot_dir:
        snapshot = Path(snapshot_dir) / "policy.yaml"
        snapshot.write_bytes(policy_bytes)
        with worktree_context(repo_path, start, baseline_worktree_name(run_id)) as worktree:
            exec_config = ExecutionConfig(
                policy_path=snapshot,
                trace_dir=worktree / "clo" / "traces",
                project_dir=repo_path,
                run_id=run_id,
                experiment_id="baseline",
                attempt_id=attempt_id,
                experiment_dir=baseline_dir,
                output_dir=leaf,
                env=environments.runner,
            )
            baseline_eval: EvaluationResult | None = None
            failure: PlatformFailure | None = None
            blocked: list[str] = []
            try:
                baseline_eval, blocked = _measure_baseline(
                    config, worktree, start, environments, exec_config
                )
            except PlatformFailure as exc:
                failure = exc
            drifted = snapshot_surface(worktree, manifest.surface, parent=start) != start_tree
    # The measurement ran without yielding, so an interrupt that arrived meanwhile is still pending
    # on the task. Yield once, after cleanup and before any verdict or commit, so it is raised here.
    await asyncio.sleep(0)
    if drifted:
        message = (
            "Integrity failure: the baseline changed the surface it was measured on, "
            "so the measurement cannot be recorded"
        )
        progress.emit(ProgressEvent(run_id=run_id, phase="halt", message=message))
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason=message,
            halt=IntegrityHalt(message=message),
            completion_reason=CompletionReason.halted,
        )
    if failure is not None:
        message = f"Infrastructure failure: {failure.message}"
        progress.emit(ProgressEvent(run_id=run_id, phase="halt", message=message))
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason=message,
            halt=InfrastructureHalt(message=message),
            completion_reason=CompletionReason.halted,
        )
    unusable = (
        f"it was not submitted: {'; '.join(blocked)}"
        if blocked
        else "the run produced no comparable output"
        if baseline_eval is None
        else primary_problem(baseline_eval, primary_metric)
    )
    if baseline_eval is None or unusable is not None:
        revoke_attempt_claim(baseline_dir, attempt_id)
        progress.emit(
            ProgressEvent(run_id=run_id, phase="baseline", message=f"Baseline unusable: {unusable}")
        )
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason=(
                f"Baseline has no usable primary metric {primary_metric!r} ({unusable}); "
                "nothing was recorded. Fix the plugin and use a new run id."
            ),
            completion_reason=CompletionReason.baseline_unusable,
        )
    progress.emit(
        ProgressEvent(
            run_id=run_id,
            phase="baseline",
            message=f"Baseline evaluation: metrics={baseline_eval.aggregate_metrics}",
        )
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
        policy=policy_bytes,
        branch=branch,
        cwd=repo_path,
    )
    recorded = derive_baseline(get_raw_experiment_commits(branch, cwd=repo_path))
    if recorded is None:
        raise GitError(f"The baseline just recorded on {branch} cannot be read back")
    return recorded


def _discard_interrupted_output(
    run_output: Path, run_id: str, worktrees: Sequence[Path], *, recorded: set[str]
) -> None:
    """Remove the leaves of each unrecorded experiment a killed process left a worktree for.

    A registered orphaned worktree ``wt-<run>-<experiment>`` is the only evidence of interrupted
    work. Only leaves a claim recorded and no halt retained go; any other directory under
    ``run_output`` is never touched.
    """
    for worktree in worktrees:
        experiment_id = worktree.name.removeprefix(f"wt-{run_id}-")
        if experiment_id not in recorded:
            discard_unretained_attempts(run_output / experiment_id)


def _discard_claimed(claimed: Sequence[Path], experiment_dir: Path) -> None:
    """Remove the leaves an unrecorded iteration claimed, and its directory if that leaves it empty."""
    for leaf in claimed:
        shutil.rmtree(leaf, ignore_errors=True)
        revoke_attempt_claim(experiment_dir, leaf.name)
    with contextlib.suppress(OSError):
        experiment_dir.rmdir()


def _retain_claimed(claimed: Sequence[Path]) -> None:
    """Keep the leaves a halted iteration claimed, partial files included, as evidence."""
    for leaf in claimed:
        retain_attempt(leaf)


async def _optimize_async(config: RunConfig) -> RunResult:
    run_id = config.run_id or generate_run_id()
    manifest = config.plugin_ctx.manifest
    policy = config.plugin_ctx.policy
    if policy is None:
        raise ValueError("RunConfig requires a PluginContext with policy loaded")
    repo_path = config.plugin_ctx.paths.root
    adapter = config.adapter

    check_declarations(manifest, policy.optimizer)
    domain_search.require_supported(adapter, policy)
    dirty = dirty_surface_paths(manifest.surface, cwd=repo_path)
    if dirty:
        raise DirtySurfaceError(dirty)

    endpoint: Endpoint = choose_endpoint(policy.optimizer)
    audit = AuditLog(repo_path, run_id)

    progress = ProgressEmitter(json_mode=config.json_output)

    try:
        environments = resolve_environments(manifest, standalone=False)
    except SecretsError as e:
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason=str(e),
            completion_reason=CompletionReason.missing_inputs,
        )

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
    resolved = await _resolve_baseline(config, run_id, branch, environments, progress)
    if isinstance(resolved, RunResult):
        return resolved
    baseline = resolved

    history = get_experiment_log(branch, cwd=repo_path)
    _discard_interrupted_output(
        output_base / run_id,
        run_id,
        discard_run_worktrees(repo_path, run_id),
        recorded={"baseline", *(r.experiment_id for r in history)},
    )
    cleanup_orphaned_worktrees(repo_path, active_run_id=run_id)
    best_experiment = derive_best_experiment(history, policy) if history else None
    experiment_count = sum(1 for r in history if r.outcome != "abandoned")
    abandoned_count = sum(1 for r in history if r.outcome == "abandoned")
    stop_reason: str | None = None
    completion_reason: CompletionReason | None = None
    abort_message: str | None = None
    turn_failure: TurnFailed | None = None
    integrity_failure = False
    infrastructure_failure = False

    while True:
        reason = check_stop(history, policy, best_experiment)
        if reason is not None:
            stop_reason = _describe_completion(reason, policy, history, best_experiment)
            completion_reason = reason
            progress.emit(
                ProgressEvent(run_id=run_id, phase="stop", message=f"Stopped: {stop_reason}")
            )
            break

        exp_id = f"exp-{experiment_count + abandoned_count + 1:03d}"
        # The iteration starts from the comparison measurement's tree, so an ineligible result is
        # never carried forward.
        comparison = derive_comparison(history, baseline)
        baseline_ref = comparison.commit_sha

        experiment_dir = output_base / run_id / exp_id
        claimed: list[Path] = []
        try:
            with worktree_context(repo_path, baseline_ref, f"wt-{run_id}-{exp_id}") as worktree:
                iteration_input = IterationInput(
                    repo_path=repo_path,
                    worktree_path=worktree,
                    manifest=manifest,
                    policy=policy,
                    adapter=adapter,
                    history=history,
                    comparison=comparison,
                    run_id=run_id,
                    experiment_id=exp_id,
                    baseline_ref=baseline_ref,
                    experiment_dir=experiment_dir,
                    runner_env=environments.runner,
                    evaluator_env=environments.evaluator,
                    claimed=claimed,
                )

                conversation_result = await run_conversation_iteration(
                    iteration_input, endpoint=endpoint, audit=audit
                )
                if isinstance(conversation_result, AgentStop):
                    stop_reason = "agent_stop"
                    completion_reason = CompletionReason.converged
                    progress.emit(
                        ProgressEvent(run_id=run_id, phase="stop", message=f"Stopped: {stop_reason}")
                    )
                    _discard_claimed(claimed, experiment_dir)
                    break
                terminal: IterationTerminal = conversation_result
                if (
                    isinstance(terminal, SuccessEvalOutput)
                    and snapshot_surface(worktree, manifest.surface, parent=baseline_ref)
                    != terminal.surface_tree
                ):
                    _retain_claimed(claimed)
                    integrity_failure = True
                    abort_message = (
                        f"Integrity failure: the surface of {exp_id} differs from the one that "
                        "entered its measurement, so the measured tree cannot be recorded"
                    )
                    break
        except (KeyboardInterrupt, asyncio.CancelledError):
            # An interrupt discards the attempt: the worktree is already gone
            # (``worktree_context``); remove its output and let the interrupt pass.
            _discard_claimed(claimed, experiment_dir)
            raise
        except OutputClaimError:
            _retain_claimed(claimed)
            raise
        except PlatformFailure as exc:
            _retain_claimed(claimed)
            abort_message = f"Infrastructure failure: {exc.message}"
            infrastructure_failure = True
            break
        except TurnFailed as exc:
            # An experimenter turn ended without a structured reply: halt without consuming an
            # abandoned-iteration slot; nothing is recorded for this iteration.
            _discard_claimed(claimed, experiment_dir)
            turn_failure = exc
            abort_message = str(exc)
            break

        output_subpath = f"{run_id}/{exp_id}"
        if terminal.attempt_id is not None:
            output_subpath += f"/{terminal.attempt_id}"
        record = build_record(
            terminal,
            run_id=run_id,
            experiment_id=exp_id,
            primary_metric=primary_metric,
            comparison=comparison,
        )

        if isinstance(terminal, AbandonSignal):
            # Marker commit; abandoned iterations do not consume max_iterations.
            record.commit_sha = commit_abandoned(
                run_id=run_id,
                experiment_id=exp_id,
                reason=terminal.reason,
                attempts=terminal.attempts,
                check_retries=record.check_retries,
                repairs=record.repairs,
                measured_parent=record.measured_parent,
                primary_metric=primary_metric,
                primary_before=record.primary_before,
                evidence_ref=record.evidence_ref,
                output_subpath=output_subpath,
                branch=branch,
                cwd=repo_path,
            )
            abandoned_count += 1
            record.output_subpath = output_subpath
            history.append(record)
            progress.emit(
                ProgressEvent(
                    run_id=run_id,
                    phase="abandoned",
                    message=(
                        f"{exp_id} abandoned ({terminal.reason}); "
                        f"abandoned_count={abandoned_count}"
                    ),
                )
            )
            continue

        experiment_count += 1
        record.commit_sha = commit_experiment(
            run_id=run_id,
            experiment_id=exp_id,
            hypothesis=record.hypothesis,
            primary_metric=record.primary_metric,
            primary_before=record.primary_before,
            primary_after=record.primary_after,
            metrics_before=record.metrics_before,
            metrics_after=record.metrics_after,
            measured_parent=record.measured_parent,
            check_retries=record.check_retries,
            repairs=record.repairs,
            constraints=record.constraints,
            evidence_ref=record.evidence_ref,
            lesson=record.lesson,
            output_subpath=output_subpath,
            branch=branch,
            tree=terminal.surface_tree,
            cwd=repo_path,
        )
        record.output_subpath = output_subpath
        history.append(record)
        best_experiment = derive_best_experiment(history, policy)

    if abort_message is not None:
        # A halt (a turn failed) or an infrastructure failure (the evaluated surface changed,
        # ADR-0012): nothing is recorded for the experiment in flight.
        halt: ConversationHalt | IntegrityHalt | InfrastructureHalt | None = None
        if integrity_failure:
            halt = IntegrityHalt(message=abort_message)
        elif infrastructure_failure:
            halt = InfrastructureHalt(message=abort_message)
        elif turn_failure is not None:
            halt = ConversationHalt(
                subtype=turn_failure.subtype,
                is_error=turn_failure.is_error,
                message=str(turn_failure),
                halt_kind=turn_failure.halt_kind or "unclassified",
            )
        progress.emit(ProgressEvent(run_id=run_id, phase="halt", message=abort_message))
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason=abort_message,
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
    raw = get_raw_experiment_commits(branch, cwd=cwd)
    history = derive_experiment_log(raw)
    baseline = derive_baseline(raw)
    best = derive_best_experiment(history, policy)
    stall = derive_stall_count(history, policy)

    run_id = baseline.run_id if baseline else history[0].run_id if history else ""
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
    """Render the operator-facing ``stop_reason`` for the stop condition that fired."""
    sc = policy.stop_conditions

    if reason is CompletionReason.budget_exhausted:
        experiment_count = sum(1 for r in history if r.outcome != "abandoned")
        if sc.max_iterations and experiment_count >= sc.max_iterations:
            return f"max_iterations reached ({sc.max_iterations})"
        return f"max_abandoned_iterations reached ({sc.max_abandoned_iterations})"

    if target_reached(policy, best_experiment):
        return f"target_score reached ({sc.target_score})"
    return f"no_improvement_after reached ({sc.no_improvement_after} consecutive)"
