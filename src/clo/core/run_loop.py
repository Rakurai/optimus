from __future__ import annotations

import asyncio
import shutil
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel
from pydantic import Field as PydField

from clo.adapters.base import PlatformAdapter
from clo.core.abandon_envelope import abandon_stage, release_envelope
from clo.core.audit import AuditLog
from clo.core.conversation import HaltKind, TurnFailed
from clo.core.endpoint import Endpoint, choose_endpoint
from clo.core.experiment_history import (
    derive_baseline,
    derive_best_experiment,
    derive_measured_parent,
    derive_stall_count,
)
from clo.core.git_ops import (
    DirtySurfaceError,
    MeasuredInputsChanged,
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
    interrupted_attempts,
    resolve_commit,
    snapshot_surface,
    starting_tree_commit,
    verify_measured_surface,
    worktree_context,
)
from clo.core.goal_evaluator import GoalEvaluator, MetricTrajectoryEvaluator, target_reached
from clo.core.iteration import AgentStop, run_conversation_iteration
from clo.core.plugin_context import PluginContext
from clo.core.progress import ProgressEmitter, ProgressEvent
from clo.core.secrets import SecretsError, load_secrets, scope_secrets_for_plugin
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
from clo.models.manifest import Manifest
from clo.models.policy import Policy


class ObserverHalt(BaseModel):
    """Typed signal that an :class:`IterationObserver` raised, halting the chain.

    Attached to :attr:`RunResult.halt` so the CLI dispatches on the discriminated
    union without string-matching ``stop_reason``. The observer seam
    (PRD #50 F1) fires synchronously after each commit; if it raises, the
    chain cannot proceed (the next iteration would see stale meta-layer
    state), so we surface the failure as a halt rather than an abandoned
    slot. Exits with code 2, same path as a conversation halt.
    """

    kind: Literal["observer"] = "observer"
    message: str


class ConversationHalt(BaseModel):
    """Typed signal that an experimenter turn ended without a structured reply.

    Attached to :attr:`RunResult.halt`. A halt does not consume an abandoned-iteration slot.
    ``halt_kind`` names the classified ending.
    """

    kind: Literal["conversation"] = "conversation"
    halt_kind: HaltKind
    subtype: str
    is_error: bool
    message: str


HaltSignal = Annotated[ObserverHalt | ConversationHalt, PydField(discriminator="kind")]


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
    """Construct an :class:`ExperimentRecord` from an iteration terminal.

    Pure function: no git I/O, no commit. The caller stamps ``commit_sha``
    and ``output_subpath`` after committing. Pattern-matches on the three
    terminal types — :class:`SuccessEvalOutput`,
    :class:`FailureEvalOutput`, :class:`AbandonSignal` — so the iteration's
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


def _verify_baseline(
    worktree: Path, manifest: Manifest, start: str, measured: str, when: str
) -> None:
    verify_measured_surface(
        worktree, manifest.surface, parent=start, measured=measured, when=when
    )


def _resolve_baseline(
    config: RunConfig,
    run_id: str,
    branch: str,
    plugin_env: dict[str, str],
    progress: ProgressEmitter,
    interrupted: set[str],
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
    policy_bytes = config.plugin_ctx.policy_bytes
    if policy_bytes is None:
        # A context built without load(): no earlier read to stay consistent with.
        policy_bytes = (config.policy_path or config.plugin_ctx.paths.policy).read_bytes()
    discard_run_worktrees(repo_path, run_id)
    head = get_head_sha(cwd=repo_path)
    from_sha = resolve_commit(config.from_rev or "HEAD", cwd=repo_path)
    if from_sha is None:
        raise ValueError(f"Revision {config.from_rev!r} names no commit")
    start, _ = starting_tree_commit(manifest.surface, rev=from_sha, parent=head, cwd=repo_path)
    baseline_dir = repo_path / "clo" / "output" / run_id / "baseline"
    if "baseline" in interrupted:
        shutil.rmtree(baseline_dir, ignore_errors=True)
    elif baseline_dir.exists():
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason=_claimed_reason(baseline_dir),
        )
    with tempfile.TemporaryDirectory(prefix="clo-policy-") as snapshot_dir:
        snapshot = Path(snapshot_dir) / "policy.yaml"
        snapshot.write_bytes(policy_bytes)
        with worktree_context(repo_path, start, baseline_worktree_name(run_id)) as worktree:
            exec_config = ExecutionConfig(
                project_dir=repo_path,
                run_id=run_id,
                experiment_id="baseline",
                attempt_id="attempt-1",
                experiment_dir=baseline_dir,
                output_dir=baseline_dir,
                policy_path=snapshot,
                trace_dir=worktree / "clo" / "traces",
                env=plugin_env,
            )
            measured = snapshot_surface(worktree, manifest.surface, parent=start)
            try:
                runner_output = adapter.run(worktree, manifest, exec_config)
                _verify_baseline(worktree, manifest, start, measured, "during the runner")
                baseline_eval = adapter.evaluate(runner_output, worktree, manifest)
                _verify_baseline(worktree, manifest, start, measured, "during evaluation")
            except MeasuredInputsChanged as exc:
                return RunResult(
                    run_id=run_id,
                    status=RunStatus.aborted,
                    stop_reason=f"{exc} (baseline)",
                    completion_reason=CompletionReason.halted,
                )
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
        # The runner's copy is never touched again; record from a fresh path outside it.
        with tempfile.TemporaryDirectory(prefix="clo-policy-record-") as record_dir:
            record = Path(record_dir) / "policy.yaml"
            record.write_bytes(policy_bytes)
            commit_baseline(
                run_id=run_id,
                primary_metric=primary_metric,
                metrics=baseline_eval.aggregate_metrics,
                constraints=baseline_eval.constraints,
                evidence_ref=baseline_eval.evidence_ref,
                start=start,
                parent=head,
                from_sha=from_sha,
                policy_path=record,
                policy_snapshot_as="clo/policy.yaml",
                branch=branch,
                cwd=repo_path,
            )
    return derive_baseline(get_raw_experiment_commits(branch, cwd=repo_path)), baseline_eval


def _claimed_reason(location: Path) -> str:
    return (
        f"Output location {location} is already claimed by earlier output that this run does "
        "not own; nothing was run. Move or remove it, or use a new run id."
    )


def _discard_uncommitted_output(
    run_output: Path, history: Sequence[ExperimentRecord], interrupted: set[str]
) -> None:
    """Remove the output of experiments a killed attempt of this run left behind.

    Only an ``exp-*`` directory that no recorded experiment names and whose attempt left its
    worktree behind (``wt-<run>-<exp>``) is owned by the run; any other claim stays untouched.
    """
    if not run_output.is_dir():
        return
    recorded = {r.experiment_id for r in history}
    for entry in run_output.glob("exp-*"):
        if entry.is_dir() and entry.name not in recorded and entry.name in interrupted:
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

    endpoint: Endpoint = choose_endpoint("experimenter", policy.optimizer)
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
    interrupted = interrupted_attempts(repo_path, run_id)
    resolved = _resolve_baseline(config, run_id, branch, plugin_env, progress, interrupted)
    if isinstance(resolved, RunResult):
        return resolved
    baseline, baseline_eval = resolved

    discard_run_worktrees(repo_path, run_id)
    cleanup_orphaned_worktrees(repo_path, active_run_id=run_id)

    history = get_experiment_log(branch, cwd=repo_path)
    _discard_uncommitted_output(output_base / run_id, history, interrupted)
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
    # The prior iteration's terminal is threaded into the next iteration via
    # ``IterationInput.prior_terminal`` (the observer's ``IterationContext`` carries it).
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
        if (output_base / run_id / exp_id).exists():
            abort_message = _claimed_reason(output_base / run_id / exp_id)
            break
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
                    experiment_dir=output_base / run_id / exp_id,
                    prior_terminal=prior_terminal,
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
                    shutil.rmtree(output_base / run_id / exp_id, ignore_errors=True)
                    break
                terminal: IterationTerminal = conversation_result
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
                        shutil.rmtree(output_base / run_id / exp_id, ignore_errors=True)
                        break
        except (KeyboardInterrupt, asyncio.CancelledError):
            # An interrupt discards the attempt: the worktree is already gone
            # (``worktree_context``); remove its output and let the interrupt pass.
            shutil.rmtree(output_base / run_id / exp_id, ignore_errors=True)
            raise
        except TurnFailed as exc:
            # An experimenter turn ended without a structured reply: halt without consuming an
            # abandoned-iteration slot; nothing is recorded for this iteration.
            shutil.rmtree(output_base / run_id / exp_id, ignore_errors=True)
            turn_failure = exc
            abort_message = str(exc)
            break
        except MeasuredInputsChanged as exc:
            shutil.rmtree(output_base / run_id / exp_id, ignore_errors=True)
            abort_message = f"{exc} ({exp_id})"
            break

        # The next iteration's opening turn is told how this one ended.
        prior_terminal = terminal

        output_subpath = f"{run_id}/{exp_id}"
        if isinstance(terminal, SuccessEvalOutput) and terminal.attempt_id is not None:
            output_subpath = f"{output_subpath}/{terminal.attempt_id}"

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
            shutil.rmtree(output_base / run_id / exp_id, ignore_errors=True)
            break

        if isinstance(terminal, AbandonSignal):
            # Marker commit; abandoned iterations do not consume max_iterations.
            # The envelope is the single source of truth for the reason — its
            # discriminator drives the CLO-Abandoned trailer and the progress
            # log, so the marker and the log can never drift on the spelling.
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
        # the chain, since the next iteration cannot proceed with stale
        # meta-layer state (exit code 2, like any halt). Or the evaluated
        # surface changed after evaluation (ADR-0012): abort with nothing
        # recorded for that experiment.
        halt: HaltSignal | None = None
        if observer_halt_msg is not None:
            abort_message = f"Iteration observer failed: {observer_halt_msg}"
            halt = ObserverHalt(message=observer_halt_msg)
        elif turn_failure is not None:
            halt = ConversationHalt(
                subtype=turn_failure.subtype,
                is_error=turn_failure.is_error,
                message=str(turn_failure),
                halt_kind=turn_failure.halt_kind or "unclassified",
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
