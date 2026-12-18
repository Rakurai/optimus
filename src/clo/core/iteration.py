"""One iteration as one experimenter conversation.

The conversation edits the candidate worktree with file tools; this module drives the turns around
it: opening, the Check stage and its ``check`` turns, the runner and its ``repair`` turns, then
evaluation and the ``evaluation`` turn. Every piece of feedback the conversation receives is built
by :func:`~clo.core.release.release`. The result is a terminal (``SuccessEvalOutput`` or
``AbandonSignal``) or an :class:`AgentStop`. :class:`~clo.core.conversation.TurnFailed` propagates to the run loop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from clo.adapters.base import DomainPlatform, PlatformAdapter
from clo.adapters.base_adapter import (
    PlatformFailure,
    claimed_attempts,
    evaluate_checked,
    platform_call,
    retain_attempt,
)
from clo.core import domain_search
from clo.core.audit import AuditLog
from clo.core.conversation import Conversation, TurnFailed, open_conversation
from clo.core.endpoint import Endpoint
from clo.core.experiment_history import Comparison
from clo.core.git_ops import get_diff_stat, get_diff_text, snapshot_surface
from clo.core.proposer_precheck import (
    check_surface_compliance,
    check_syntax,
    resolve_effective_surface,
)
from clo.core.release import (
    CheckFeedback,
    EvaluationFeedback,
    OpeningFeedback,
    PriorExperiment,
    Released,
    RepairFeedback,
    SurfaceItem,
    release,
)
from clo.models.conversation import CheckContext, CheckObjection, TurnReply
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput
from clo.models.experiment import AbandonReason, ExperimentRecord, primary_problem
from clo.models.manifest import Manifest
from clo.models.policy import Policy


@dataclass
class IterationInput:
    """The run loop's input to one iteration."""

    repo_path: Path
    worktree_path: Path
    manifest: Manifest
    policy: Policy
    adapter: PlatformAdapter
    comparison: Comparison
    """The measurement the experiment starts from and is compared with."""
    run_id: str
    experiment_id: str
    baseline_ref: str
    experiment_dir: Path
    """Stable evidence directory of the experiment; each execution claims a leaf inside it."""
    runner_env: dict[str, str] = field(default_factory=dict)
    evaluator_env: dict[str, str] = field(default_factory=dict)
    claimed: list[Path] = field(default_factory=list)
    """Output leaves this iteration created, so an abandoned iteration removes only those.

    A prepared platform's settled attempt is retained instead and never listed here."""
    history: list[ExperimentRecord] = field(default_factory=list)


@dataclass
class SuccessEvalOutput:
    """Terminal of an iteration that produced a scored, comparable result."""

    hypothesis: str
    lesson: str
    evaluation_result: EvaluationResult
    surface_tree: str
    """The surface tree that entered the measured execution; the commit boundary compares it."""
    attempt_id: str
    """The attempt whose output earned the score."""
    check_retries: int = 0
    repairs: int = 0


@dataclass(frozen=True)
class AbandonSignal:
    """Terminal of an iteration whose conversation could not produce an acceptable candidate.

    ``attempts`` counts the Check attempts or repairs that ran out; it is ``0`` for a malformed
    reply or a measurement with no usable primary. ``check_retries`` and ``repairs`` count the
    feedback rounds that actually ran before the abandonment, whatever its reason. A broken
    evaluator is not an abandonment: :class:`~clo.adapters.base_adapter.PlatformFailure`
    propagates to the run loop, which halts.
    """

    reason: AbandonReason
    attempts: int = 0
    attempt_id: str | None = None
    """The last attempt that executed, if any."""
    check_retries: int = 0
    repairs: int = 0
    evidence_ref: str | None = None
    """The evidence reference the evaluator supplied for the last attempt, if any."""


IterationTerminal = SuccessEvalOutput | AbandonSignal


@dataclass(frozen=True)
class AgentStop:
    """The conversation chose to stop: no further change is worth trying."""


class _Tally:
    """What actually happened in one experiment: executions, feedback rounds and evidence.

    Each actual run gets the next attempt identity: after the highest attempt any earlier
    command of this experiment claimed, and after this iteration's own. Check retries are
    counted across repairs.
    """

    def __init__(self, experiment_dir: Path) -> None:
        self.experiment_dir = experiment_dir
        self.count = 0
        self.number = 0
        self.check_retries = 0
        self.repairs = 0
        self.evidence_ref: str | None = None

    def next(self) -> str:
        self.count += 1
        self.number = max([self.number, *claimed_attempts(self.experiment_dir)]) + 1
        return f"attempt-{self.number:03d}"

    @property
    def last(self) -> str | None:
        return f"attempt-{self.number:03d}" if self.count else None


class _Malformed(Exception):  # noqa: N818 - internal control flow
    """The turn ended without a usable reply; the iteration abandons."""

    def __init__(self, reason: AbandonReason, detail: str) -> None:
        super().__init__(detail)
        self.reason: AbandonReason = reason


async def _send(
    conversation: Conversation,
    feedback: Released,
    reason: AbandonReason = "proposal_malformed",
) -> TurnReply:
    """Send a turn; a missing or malformed reply becomes :class:`_Malformed`, a halt propagates."""
    try:
        return await conversation.send(feedback)
    except TurnFailed as exc:
        if exc.halt_kind is None:
            raise _Malformed(reason, str(exc)) from exc
        raise


def _proposal(reply: TurnReply) -> str | None:
    """The hypothesis of a proposing reply, or ``None`` when the conversation chose to stop."""
    if reply.stop:
        return None
    if not reply.hypothesis.strip():
        raise _Malformed("proposal_malformed", "the reply has an empty hypothesis")
    return reply.hypothesis


def _prior(record: ExperimentRecord) -> PriorExperiment:
    return PriorExperiment(
        hypothesis=record.hypothesis,
        outcome=record.outcome,
        metrics=record.metrics_after,
        constraints=record.constraints,
        lesson=record.lesson,
    )


def _opening(inp: IterationInput, adapter: PlatformAdapter) -> OpeningFeedback:
    surface = [
        SurfaceItem(id=s.id, kind=s.kind, path=s.path, description=s.description)
        for s in resolve_effective_surface(inp.manifest, inp.policy)
    ]
    return OpeningFeedback(
        primary_metric=inp.policy.objective.primary_metric,
        direction=inp.policy.objective.direction.value,
        constraint_names=list(inp.comparison.constraints),
        surface=surface,
        parent_metrics=inp.comparison.metrics,
        parent_constraints=inp.comparison.constraints,
        prior_experiments=[_prior(r) for r in inp.history],
        prompt_fragment=adapter.prompt_fragment(),
    )


def _check_stage(
    inp: IterationInput, adapter: PlatformAdapter, attempt: int
) -> tuple[list[CheckObjection], domain_search.Checked | None]:
    """The framework floor on the effective surface, then the platform's checks, on the diff.

    A platform that offers domain preparation prepares the candidate once the floor passes and its
    actual effects are compared with the caller's grant; its ``check`` still runs, and every
    objection of the round goes back together. The prepared candidate is returned with them.
    """
    worktree = inp.worktree_path
    changed = get_diff_stat(cwd=worktree, baseline=inp.baseline_ref)
    if not changed:
        return [
            CheckObjection(
                severity="high", message="The candidate changes nothing; make an edit."
            )
        ], None
    floor = [
        f"{e.path}: {e.message}"
        for e in check_surface_compliance(changed, resolve_effective_surface(inp.manifest, inp.policy))
    ]
    for rel in changed:
        floor.extend(f"{rel}: {e.message}" for e in check_syntax(worktree / rel))
    if floor:
        return [CheckObjection(severity="high", message=m) for m in floor], None
    checked: domain_search.Checked | None = None
    objections: list[CheckObjection] = []
    if isinstance(adapter, DomainPlatform):
        checked = domain_search.check(
            adapter,
            worktree,
            project=inp.repo_path,
            base=inp.baseline_ref,
            manifest=inp.manifest,
            policy=inp.policy,
        )
        objections = [CheckObjection(severity="high", message=m) for m in checked.objections]
    context = CheckContext(
        worktree_path=worktree,
        manifest=inp.manifest,
        policy=inp.policy,
        run_id=inp.run_id,
        experiment_id=inp.experiment_id,
        attempt=attempt,
    )
    diff = get_diff_text(cwd=worktree, baseline=inp.baseline_ref)
    return objections + list(adapter.check(diff, context)), checked


def _execute(
    inp: IterationInput,
    adapter: PlatformAdapter,
    checked: domain_search.Checked | None,
    config: ExecutionConfig,
) -> tuple[RunnerOutput, str | None]:
    """One execution of the checked candidate and, when it is a known failure, its description.

    A platform that offers domain preparation runs through the shared domain steps, so an outcome
    that is not known halts instead of reaching scoring. Any other platform runs as before.
    """
    if checked is None:
        output = platform_call(PlatformFailure, "runner", adapter.run, inp.worktree_path, inp.manifest, config)
        return output, None
    if checked.context is None:
        raise RuntimeError("a candidate with objections reached execution")
    ran = domain_search.run(
        adapter,
        checked.context,
        inp.worktree_path,
        project=inp.repo_path,
        manifest=inp.manifest,
        config=config,
    )
    if not ran.failed:
        return ran.output, None
    described = platform_call(PlatformFailure, "runner", adapter.describe_runner_output, ran.output)
    return ran.output, f"{described}\n{ran.detail}" if ran.detail else described


def _abandon(reason: AbandonReason, tally: _Tally, *, attempts: int = 0) -> AbandonSignal:
    return AbandonSignal(
        reason,
        attempts=attempts,
        attempt_id=tally.last,
        check_retries=tally.check_retries,
        repairs=tally.repairs,
        evidence_ref=tally.evidence_ref,
    )


async def run_conversation_iteration(
    inp: IterationInput, *, endpoint: Endpoint, audit: AuditLog
) -> IterationTerminal | AgentStop:
    """Run one iteration as one conversation on the candidate worktree ``inp.worktree_path``."""
    adapter = inp.adapter
    stop = inp.policy.stop_conditions
    tally = _Tally(inp.experiment_dir)
    async with open_conversation(
        inp.worktree_path,
        endpoint=endpoint,
        optimizer=inp.policy.optimizer,
        audit=audit,
        experiment_id=inp.experiment_id,
        surface=resolve_effective_surface(inp.manifest, inp.policy),
    ) as conversation:
        try:
            return await _drive(
                conversation,
                inp,
                adapter,
                stop.check_retry_cap,
                stop.repair_attempts_cap,
                tally,
            )
        except _Malformed as exc:
            return _abandon(exc.reason, tally)


async def _drive(
    conversation: Conversation,
    inp: IterationInput,
    adapter: PlatformAdapter,
    check_cap: int,
    repair_cap: int,
    tally: _Tally,
) -> IterationTerminal | AgentStop:
    reply = await _send(conversation, release(_opening(inp, adapter)))
    attempt = 0
    failed_tree: str | None = None
    failure: str | None = None
    while True:
        hypothesis = _proposal(reply)
        if hypothesis is None:
            return AgentStop()
        checks = 0
        while True:
            attempt += 1
            objections, checked = _check_stage(inp, adapter, attempt)
            if not objections:
                break
            if checks >= check_cap:
                return _abandon("check_burnout", tally, attempts=checks + 1)
            checks += 1
            tally.check_retries += 1
            reply = await _send(conversation, release(CheckFeedback(objections=objections)))
            hypothesis = _proposal(reply)
            if hypothesis is None:
                return AgentStop()

        measured_tree = (
            checked.tree
            if checked is not None
            else snapshot_surface(inp.worktree_path, inp.manifest.surface, parent=inp.baseline_ref)
        )
        if failed_tree != measured_tree:
            attempt_id = tally.next()
            leaf = inp.experiment_dir / attempt_id
            config = ExecutionConfig(
                policy_path=inp.worktree_path / "clo" / "policy.yaml",
                trace_dir=inp.worktree_path / "clo" / "traces",
                project_dir=inp.repo_path,
                run_id=inp.run_id,
                experiment_id=inp.experiment_id,
                attempt_id=attempt_id,
                experiment_dir=inp.experiment_dir,
                output_dir=leaf,
                env=inp.runner_env,
            )
            fresh = not leaf.exists()
            settled = False
            try:
                output, failure = _execute(inp, adapter, checked, config)
                settled = checked is not None
            finally:
                if fresh and leaf.exists():
                    if settled:
                        retain_attempt(leaf)
                    else:
                        inp.claimed.append(leaf)
            if failure is None and platform_call(
                PlatformFailure, "runner", adapter.has_comparable_output, output
            ):
                break
            failed_tree = measured_tree
        if tally.repairs >= repair_cap:
            return _abandon("repair_burnout", tally, attempts=tally.repairs)
        tally.repairs += 1
        if failure is None:
            failure = platform_call(
                PlatformFailure, "runner", adapter.describe_runner_output, output
            )
        reply = await _send(conversation, release(RepairFeedback(runner_failure=failure)))

    evaluator_config = config.model_copy(update={"env": inp.evaluator_env})
    result = evaluate_checked(adapter, output, inp.worktree_path, inp.manifest, evaluator_config)
    tally.evidence_ref = result.evidence_ref
    unusable = primary_problem(result, inp.policy.objective.primary_metric)
    if unusable is not None:
        return _abandon(unusable, tally)
    lesson_reply = await _send(
        conversation,
        release(
            EvaluationFeedback(
                metrics=result.aggregate_metrics,
                constraints=dict(result.constraints),
                evidence_ref=result.evidence_ref,
            )
        ),
        "lesson_malformed",
    )
    if not lesson_reply.lesson.strip():
        raise _Malformed("lesson_malformed", "the reply has an empty lesson")
    return SuccessEvalOutput(
        hypothesis=hypothesis,
        lesson=lesson_reply.lesson,
        evaluation_result=result,
        surface_tree=measured_tree,
        attempt_id=attempt_id,
        check_retries=tally.check_retries,
        repairs=tally.repairs,
    )
