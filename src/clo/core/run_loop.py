from __future__ import annotations

import asyncio
import fcntl
import hashlib
import re
import shutil
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from pydantic import Field as PydField

from clo.adapters.base import PlatformAdapter
from clo.adapters.base_adapter import PlatformFailure
from clo.core.audit import AuditLog
from clo.core.conversation import HaltKind, TurnFailed
from clo.core.endpoint import Endpoint, choose_endpoint
from clo.core.experiment_history import derive_best_experiment
from clo.core.git_ops import (
    BranchMovedError,
    branch_tip,
    commit_abandoned,
    commit_experiment,
    generate_run_id,
    get_goal_history,
    get_recent_cards,
    refuse_dirty_checkout,
    refuse_other_checkout,
    registered_worktrees,
    remove_worktree,
    worktree_context,
)
from clo.core.iteration import (
    AbandonSignal,
    AgentStop,
    IterationInput,
    IterationTerminal,
    run_conversation_iteration,
)
from clo.core.plugin_context import PluginContext
from clo.core.progress import ProgressEmitter, ProgressEvent
from clo.core.secrets import SecretsError, check_declarations, resolve_environments
from clo.core.stop_check import check_stop, target_reached
from clo.models.experiment import (
    CompletionReason,
    ExperimentRecord,
    RunStatus,
)
from clo.models.policy import Policy

CARD_COUNT = 10
"""Recorded cards on the branch the builder is shown."""


class RunInProgressError(Exception):
    """Another run holds this project's lock."""

    code = "RUN_IN_PROGRESS"

    @property
    def message(self) -> str:
        return str(self)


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


class InfrastructureHalt(BaseModel):
    """Typed signal that the runner or evaluator is broken.

    A halt does not consume an abandoned-iteration slot. The message is fixed text; it holds no
    process output and no exception text.
    """

    kind: Literal["infrastructure"] = "infrastructure"
    message: str


def build_record(
    terminal: IterationTerminal, *, run_id: str, experiment_id: str, primary_metric: str
) -> ExperimentRecord:
    """Construct an :class:`ExperimentRecord` from a try's terminal.

    Pure function: no git I/O, no commit. The caller stamps ``commit_sha`` and ``output_subpath``
    after committing.
    """
    if isinstance(terminal, AbandonSignal):
        return ExperimentRecord(
            run_id=run_id,
            experiment_id=experiment_id,
            outcome="abandoned",
            hypothesis=terminal.hypothesis,
            abandon_reason=terminal.reason,
            abandon_attempts=terminal.attempts,
            check_retries=terminal.check_retries,
            repairs=terminal.repairs,
            primary_metric=primary_metric,
        )
    result = terminal.evaluation_result
    metrics = result.aggregate_metrics if result is not None else {}
    return ExperimentRecord(
        run_id=run_id,
        experiment_id=experiment_id,
        outcome="measured" if terminal.scored else "unscored",
        hypothesis=terminal.hypothesis,
        lesson=terminal.lesson,
        primary_metric=primary_metric,
        primary_after=metrics.get(primary_metric) if terminal.scored else None,
        metrics_after=metrics,
        check_retries=terminal.check_retries,
        repairs=terminal.repairs,
        constraints=dict(result.constraints) if result is not None else {},
        evidence_ref=result.evidence_ref if result is not None else None,
        evaluator_feedback=(result.feedback or "") if result is not None else "",
    )


class RunResult(BaseModel):
    run_id: str
    branch: str = ""
    status: RunStatus
    stop_reason: str = ""
    total_experiments: int = 0
    best_experiment: ExperimentRecord | None = None
    best_metrics: dict[str, float] = PydField(default_factory=dict)
    experiments: list[ExperimentRecord] = PydField(default_factory=list)
    halt: ConversationHalt | InfrastructureHalt | None = PydField(
        default=None, discriminator="kind"
    )
    completion_reason: CompletionReason | None = None
    scoring_error: str | None = None
    """Why a committed change has no score or lesson (the evaluator or its turn failed)."""


@dataclass
class RunConfig:
    plugin_ctx: PluginContext
    adapter: PlatformAdapter
    branch: str
    instruction: str | None = None
    """Present: one try that applies it. Absent: the experiment loop."""
    supplied: dict[str, bytes] = field(default_factory=dict)
    """Repository-relative path to bytes, written into every try's worktree and commit."""
    json_output: bool = False


@contextmanager
def _project_lock(root: Path) -> Iterator[None]:
    """Hold the project's run lock; the OS drops it when the process dies."""
    lock_dir = root / ".clo-worktrees"
    lock_dir.mkdir(exist_ok=True)
    with (lock_dir / "run.lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunInProgressError("Another clo run holds this project's lock.") from None
        yield


def optimize(config: RunConfig) -> RunResult:
    root = config.plugin_ctx.paths.root
    with _project_lock(root):
        refuse_other_checkout(config.branch, cwd=root)
        refuse_dirty_checkout(config.branch, cwd=root)
        run_id = generate_run_id()
        while (root / "clo" / "output" / run_id).exists():
            time.sleep(0.2)
            run_id = generate_run_id()
        try:
            return asyncio.run(_optimize_async(config, run_id))
        finally:
            _drop_unused_run_output(root / "clo" / "output" / run_id)


def _drop_unused_run_output(run_dir: Path) -> None:
    """Remove the run's output directory when no try left output, the audit log included."""
    if run_dir.is_dir() and all(entry.name == "audit.jsonl" for entry in run_dir.iterdir()):
        shutil.rmtree(run_dir, ignore_errors=True)


_WORKTREE_NAME = re.compile(r"wt-(?P<run>.+)-(?P<exp>exp-\d+)")


def _cleanup_orphans(root: Path) -> None:
    """Remove what a killed run left: every registered worktree here, and its try's output."""
    for worktree in registered_worktrees(root):
        remove_worktree(root, worktree)
        named = _WORKTREE_NAME.fullmatch(worktree.name)
        if named:
            shutil.rmtree(root / "clo" / "output" / named["run"] / named["exp"], ignore_errors=True)


def goal_hash(policy_bytes: bytes, supplied: Mapping[str, bytes]) -> str:
    """A short hash of the goal inputs: the policy bytes and every file supplied with the command."""
    digest = hashlib.sha256(policy_bytes)
    for dest in sorted(supplied):
        digest.update(b"\0" + dest.encode() + b"\0" + hashlib.sha256(supplied[dest]).digest())
    return digest.hexdigest()[:12]


def _halt(exc: PlatformFailure | TurnFailed) -> ConversationHalt | InfrastructureHalt:
    if isinstance(exc, PlatformFailure):
        return InfrastructureHalt(message=f"Infrastructure failure: {exc.message}")
    return ConversationHalt(
        subtype=exc.subtype,
        is_error=exc.is_error,
        message=str(exc),
        halt_kind=exc.halt_kind or "unclassified",
    )


async def _optimize_async(config: RunConfig, run_id: str) -> RunResult:
    manifest = config.plugin_ctx.manifest
    policy = config.plugin_ctx.policy
    policy_bytes = config.plugin_ctx.policy_bytes
    if policy is None or policy_bytes is None:
        raise ValueError("RunConfig requires a PluginContext loaded with PluginContext.load")
    repo_path = config.plugin_ctx.paths.root
    adapter = config.adapter
    branch = config.branch
    instruction = config.instruction
    supplied = config.supplied

    check_declarations(manifest, policy.optimizer)
    endpoint: Endpoint = choose_endpoint(policy.optimizer)
    audit = AuditLog(repo_path, run_id)
    progress = ProgressEmitter(json_mode=config.json_output)

    try:
        environments = resolve_environments(manifest, standalone=False)
    except SecretsError as e:
        return RunResult(
            run_id=run_id,
            branch=branch,
            status=RunStatus.aborted,
            stop_reason=str(e),
            completion_reason=CompletionReason.missing_inputs,
        )

    _cleanup_orphans(repo_path)
    primary_metric = policy.objective.primary_metric
    goal = goal_hash(policy_bytes, supplied)
    history = [] if instruction is not None else get_goal_history(branch, goal, cwd=repo_path)
    best_experiment = derive_best_experiment(history, policy) if history else None
    feedback_by_sha: dict[str, str] = {}
    snapshot_paths = list(supplied)
    output_base = repo_path / "clo" / "output"
    tries = len(history)
    stop_reason = ""
    completion_reason: CompletionReason | None = None
    scoring_error: str | None = None
    halt: ConversationHalt | InfrastructureHalt | None = None

    progress.emit(
        ProgressEvent(
            run_id=run_id,
            phase="start",
            message=f"Starting {'change' if instruction is not None else 'experiment'} "
            f"on {branch}: primary_metric={primary_metric}",
        )
    )

    while True:
        if instruction is None:
            reason = check_stop(history, policy, best_experiment)
            if reason is not None:
                stop_reason = _describe_completion(reason, policy, history, best_experiment)
                completion_reason = reason
                progress.emit(
                    ProgressEvent(run_id=run_id, phase="stop", message=f"Stopped: {stop_reason}")
                )
                break

        tries += 1
        exp_id = f"exp-{tries:03d}"
        experiment_dir = output_base / run_id / exp_id
        committed = False
        try:
            tip = branch_tip(branch, cwd=repo_path)
            cards = get_recent_cards(branch, CARD_COUNT, cwd=repo_path)
            for card in cards:
                card.evaluator_feedback = feedback_by_sha.get(card.commit_sha, "")
            with worktree_context(repo_path, tip, f"wt-{run_id}-{exp_id}") as worktree:
                for dest, data in supplied.items():
                    target = worktree / dest
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                conversation_result = await run_conversation_iteration(
                    IterationInput(
                        repo_path=repo_path,
                        worktree_path=worktree,
                        manifest=manifest,
                        policy=policy,
                        adapter=adapter,
                        history=cards,
                        run_id=run_id,
                        experiment_id=exp_id,
                        tip=tip,
                        experiment_dir=experiment_dir,
                        instruction=instruction,
                        supplied_paths=snapshot_paths,
                        runner_env=environments.runner,
                        evaluator_env=environments.evaluator,
                    ),
                    endpoint=endpoint,
                    audit=audit,
                )

            if isinstance(conversation_result, AgentStop):
                stop_reason = "agent_stop"
                progress.emit(
                    ProgressEvent(run_id=run_id, phase="stop", message=f"Stopped: {stop_reason}")
                )
                if instruction is not None:
                    stop_reason = "The conversation chose to make no change; nothing was committed."
                    completion_reason = CompletionReason.abandoned
                else:
                    completion_reason = CompletionReason.converged
                break
            terminal: IterationTerminal = conversation_result
            record = build_record(
                terminal, run_id=run_id, experiment_id=exp_id, primary_metric=primary_metric
            )

            if isinstance(terminal, AbandonSignal):
                if instruction is not None:
                    stop_reason = f"The change was abandoned ({terminal.reason}); nothing was committed."
                    completion_reason = CompletionReason.abandoned
                    break
                output_subpath = (
                    f"{run_id}/{exp_id}/{terminal.attempt_id}" if terminal.attempt_id else ""
                )
                record.commit_sha = commit_abandoned(
                    run_id=run_id,
                    experiment_id=exp_id,
                    reason=terminal.reason,
                    stage=record.abandon_stage,
                    hypothesis=terminal.hypothesis,
                    attempts=terminal.attempts,
                    check_retries=record.check_retries,
                    repairs=record.repairs,
                    output_subpath=output_subpath,
                    goal=goal,
                    branch=branch,
                    tip=tip,
                    cwd=repo_path,
                )
                committed = True
                record.output_subpath = output_subpath
                history.append(record)
                progress.emit(
                    ProgressEvent(
                        run_id=run_id,
                        phase="abandoned",
                        message=f"{exp_id} abandoned ({terminal.reason})",
                    )
                )
                continue

            record.output_subpath = f"{run_id}/{exp_id}/{terminal.attempt_id}"
            record.commit_sha = commit_experiment(
                run_id=run_id,
                experiment_id=exp_id,
                hypothesis=record.hypothesis,
                primary_metric=record.primary_metric,
                primary_after=record.primary_after,
                metrics_after=record.metrics_after,
                check_retries=record.check_retries,
                repairs=record.repairs,
                constraints=record.constraints,
                evidence_ref=record.evidence_ref,
                lesson=record.lesson,
                output_subpath=record.output_subpath,
                instruction=instruction,
                goal=goal if instruction is None else None,
                branch=branch,
                tip=tip,
                tree=terminal.surface_tree,
                cwd=repo_path,
            )
            committed = True
        except (PlatformFailure, TurnFailed) as exc:
            halt = _halt(exc)
            break
        except BranchMovedError as exc:
            committed = True
            exc.output_dir = experiment_dir
            raise
        finally:
            if not committed:
                shutil.rmtree(experiment_dir, ignore_errors=True)

        history.append(record)
        feedback_by_sha[record.commit_sha] = record.evaluator_feedback
        if instruction is None:
            best_experiment = derive_best_experiment(history, policy)
        failure = terminal.failure
        if failure is None:
            if instruction is not None:
                stop_reason = "change committed"
                completion_reason = CompletionReason.changed
                break
            continue
        if instruction is not None:
            scoring_error = str(failure)
            stop_reason = "change committed"
            completion_reason = CompletionReason.changed
            break
        assert isinstance(failure, PlatformFailure | TurnFailed)
        halt = _halt(failure)
        break

    total = sum(1 for r in history if r.outcome != "abandoned")
    best_metrics = best_experiment.metrics_after if best_experiment else {}
    if halt is not None:
        progress.emit(ProgressEvent(run_id=run_id, phase="halt", message=halt.message))
        return RunResult(
            run_id=run_id,
            branch=branch,
            status=RunStatus.aborted,
            stop_reason=halt.message,
            total_experiments=total,
            best_experiment=best_experiment,
            best_metrics=best_metrics,
            experiments=history,
            halt=halt,
            completion_reason=CompletionReason.halted,
        )
    return RunResult(
        run_id=run_id,
        branch=branch,
        status=(
            RunStatus.aborted
            if completion_reason is CompletionReason.abandoned
            else RunStatus.completed
        ),
        stop_reason=stop_reason,
        total_experiments=total,
        best_experiment=best_experiment,
        best_metrics=best_metrics,
        experiments=history,
        completion_reason=completion_reason,
        scoring_error=scoring_error,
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
