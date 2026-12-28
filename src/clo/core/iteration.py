"""One try as one experimenter conversation.

The conversation edits the candidate worktree with file tools; this module drives the turns around
it: opening, the Check stage and its ``check`` turns, the runner and its ``repair`` turns, then
evaluation and the ``evaluation`` turn. Every piece of feedback the conversation receives is built
by :func:`~clo.core.release.release`. The result is a terminal (``SuccessEvalOutput`` or
``AbandonSignal``) or an :class:`AgentStop`. :class:`~clo.core.conversation.TurnFailed` before
usable output propagates to the run loop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from clo.adapters.base import PlatformAdapter
from clo.adapters.base_adapter import (
    EvaluatorFailure,
    PlatformFailure,
    evaluate_checked,
    platform_call,
)
from clo.core.audit import AuditLog
from clo.core.conversation import (
    RESPONSE_TOO_LONG,
    Conversation,
    TurnFailed,
    open_conversation,
)
from clo.core.endpoint import Endpoint
from clo.core.git_ops import get_commit_diff, get_diff_stat, get_diff_text, snapshot_surface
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
from clo.models.evaluation import EvaluationResult, ExecutionConfig
from clo.models.experiment import AbandonReason, ExperimentRecord, primary_problem
from clo.models.manifest import Manifest
from clo.models.policy import Policy


@dataclass
class IterationInput:
    """The run loop's input to one try."""

    repo_path: Path
    worktree_path: Path
    manifest: Manifest
    policy: Policy
    adapter: PlatformAdapter
    run_id: str
    experiment_id: str
    tip: str
    """The branch tip the try starts from."""
    experiment_dir: Path
    """Output directory of the try; each execution claims a leaf inside it."""
    instruction: str | None = None
    supplied_paths: list[str] = field(default_factory=list)
    """Repository paths the command supplied; they are in the worktree and in the commit tree."""
    runner_env: dict[str, str] = field(default_factory=dict)
    evaluator_env: dict[str, str] = field(default_factory=dict)
    history: list[ExperimentRecord] = field(default_factory=list)
    """The recorded cards the experimenter is shown."""


@dataclass
class SuccessEvalOutput:
    """Terminal of a try that produced usable output: the try is committed.

    ``scored`` is false when the result has no usable primary or the evaluator failed; the try is
    then committed ``unscored``. ``failure`` is what broke after the output existed (the
    evaluator, or the evaluation turn); the lesson is then empty.
    """

    hypothesis: str
    lesson: str
    evaluation_result: EvaluationResult | None
    surface_tree: str
    """The surface tree that entered the execution; it is what gets committed."""
    attempt_id: str
    """The attempt whose output is kept."""
    scored: bool = True
    check_retries: int = 0
    repairs: int = 0
    failure: Exception | None = None


@dataclass(frozen=True)
class AbandonSignal:
    """Terminal of a try whose conversation could not produce an acceptable candidate.

    ``attempts`` counts the Check attempts or repairs that ran out; it is ``0`` for a malformed
    reply. ``check_retries`` and ``repairs`` count the feedback rounds that actually ran before the
    abandonment, whatever its reason. A broken runner is not an abandonment:
    :class:`~clo.adapters.base_adapter.PlatformFailure` propagates to the run loop, which halts.
    """

    reason: AbandonReason
    hypothesis: str = ""
    attempts: int = 0
    attempt_id: str | None = None
    """The last attempt that executed, if any."""
    check_retries: int = 0
    repairs: int = 0


IterationTerminal = SuccessEvalOutput | AbandonSignal


@dataclass(frozen=True)
class AgentStop:
    """The conversation chose to stop: no further change is worth trying."""


class _Tally:
    """What actually happened in one try: executions, feedback rounds and the idea.

    Each actual run gets the next attempt identity. Check retries are counted across repairs.
    """

    def __init__(self) -> None:
        self.count = 0
        self.check_retries = 0
        self.repairs = 0
        self.hypothesis = ""

    def next(self) -> str:
        self.count += 1
        return f"attempt-{self.count:03d}"

    @property
    def last(self) -> str | None:
        return f"attempt-{self.count:03d}" if self.count else None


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
            if exc.subtype == RESPONSE_TOO_LONG:
                reason = "response_too_long"
            raise _Malformed(reason, str(exc)) from exc
        raise


def _proposal(reply: TurnReply) -> str | None:
    """The hypothesis of a proposing reply, or ``None`` when the conversation chose to stop."""
    if reply.stop:
        return None
    if not reply.hypothesis.strip():
        raise _Malformed("proposal_malformed", "the reply has an empty hypothesis")
    return reply.hypothesis


def _prior(record: ExperimentRecord, repo: Path) -> PriorExperiment:
    failed = record.outcome == "abandoned"
    return PriorExperiment(
        hypothesis=record.hypothesis,
        outcome=record.outcome,
        metrics=record.metrics_after,
        constraints=record.constraints,
        lesson=record.lesson,
        failure=f"{record.abandon_reason} at {record.abandon_stage}" if failed else "",
        diff="" if failed else get_commit_diff(record.commit_sha, cwd=repo),
        feedback=record.evaluator_feedback,
    )


def _opening(inp: IterationInput, adapter: PlatformAdapter) -> OpeningFeedback:
    surface = [
        SurfaceItem(id=s.id, kind=s.kind, path=s.path, description=s.description)
        for s in resolve_effective_surface(inp.manifest, inp.policy)
    ]
    return OpeningFeedback(
        primary_metric=inp.policy.objective.primary_metric,
        direction=inp.policy.objective.direction.value,
        surface=surface,
        instruction=inp.instruction,
        prior_experiments=[_prior(r, inp.repo_path) for r in inp.history],
        prompt_fragment=adapter.prompt_fragment(),
    )


def _check_stage(
    inp: IterationInput, adapter: PlatformAdapter, attempt: int, base: str
) -> list[CheckObjection]:
    """The framework floor on the effective surface, then the adapter's ``check``, on the diff.

    ``base`` is the branch tip with the supplied files, the state the candidate is compared with.
    """
    worktree = inp.worktree_path
    changed = get_diff_stat(cwd=worktree, baseline=base, supplied=inp.supplied_paths)
    if not changed:
        if inp.instruction is not None:
            return []
        return [
            CheckObjection(
                severity="high", message="The candidate changes nothing; make an edit."
            )
        ]
    floor = [
        f"{e.path}: {e.message}"
        for e in check_surface_compliance(changed, resolve_effective_surface(inp.manifest, inp.policy))
    ]
    for rel in changed:
        floor.extend(f"{rel}: {e.message}" for e in check_syntax(worktree / rel))
    if floor:
        return [CheckObjection(severity="high", message=m) for m in floor]
    context = CheckContext(
        worktree_path=worktree,
        manifest=inp.manifest,
        policy=inp.policy,
        run_id=inp.run_id,
        experiment_id=inp.experiment_id,
        attempt=attempt,
    )
    diff = get_diff_text(cwd=worktree, baseline=base, supplied=inp.supplied_paths)
    return list(adapter.check(diff, context))


def _abandon(reason: AbandonReason, tally: _Tally, *, attempts: int = 0) -> AbandonSignal:
    return AbandonSignal(
        reason,
        hypothesis=tally.hypothesis,
        attempts=attempts,
        attempt_id=tally.last,
        check_retries=tally.check_retries,
        repairs=tally.repairs,
    )


async def run_conversation_iteration(
    inp: IterationInput, *, endpoint: Endpoint, audit: AuditLog
) -> IterationTerminal | AgentStop:
    """Run one iteration as one conversation on the candidate worktree ``inp.worktree_path``."""
    adapter = inp.adapter
    stop = inp.policy.stop_conditions
    tally = _Tally()
    result: IterationTerminal | AgentStop | None = None
    try:
        async with open_conversation(
            inp.worktree_path,
            endpoint=endpoint,
            optimizer=inp.policy.optimizer,
            audit=audit,
            experiment_id=inp.experiment_id,
            surface=resolve_effective_surface(inp.manifest, inp.policy),
        ) as conversation:
            try:
                result = await _drive(
                    conversation,
                    inp,
                    adapter,
                    stop.check_retry_cap,
                    stop.repair_attempts_cap,
                    tally,
                    endpoint.api_key,
                )
            except _Malformed as exc:
                result = _abandon(exc.reason, tally)
    except TurnFailed as exc:
        # A conversation that fails to close after output exists does not discard the output.
        if not isinstance(result, SuccessEvalOutput):
            raise
        result.failure = result.failure or exc
    assert result is not None
    return result


async def _drive(
    conversation: Conversation,
    inp: IterationInput,
    adapter: PlatformAdapter,
    check_cap: int,
    repair_cap: int,
    tally: _Tally,
    secret: str | None,
) -> IterationTerminal | AgentStop:
    base = snapshot_surface(
        inp.worktree_path, inp.supplied_paths, parent=inp.tip, supplied=inp.supplied_paths
    )
    snapshot_paths = [e.path.rstrip("/") for e in inp.manifest.surface] + inp.supplied_paths
    reply = await _send(conversation, release(_opening(inp, adapter)))
    attempt = 0
    failed_tree: str | None = None
    failure: str | None = None
    while True:
        hypothesis = _proposal(reply)
        if hypothesis is None:
            return AgentStop()
        tally.hypothesis = hypothesis
        checks = 0
        while True:
            attempt += 1
            objections = _check_stage(inp, adapter, attempt, base)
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
            tally.hypothesis = hypothesis

        measured_tree = snapshot_surface(
            inp.worktree_path, snapshot_paths, parent=inp.tip, supplied=inp.supplied_paths
        )
        if failed_tree != measured_tree:
            attempt_id = tally.next()
            config = ExecutionConfig(
                policy_path=inp.worktree_path / "clo" / "policy.yaml",
                trace_dir=inp.worktree_path / "clo" / "traces",
                project_dir=inp.repo_path,
                run_id=inp.run_id,
                experiment_id=inp.experiment_id,
                attempt_id=attempt_id,
                experiment_dir=inp.experiment_dir,
                output_dir=inp.experiment_dir / attempt_id,
                env=inp.runner_env,
            )
            output = platform_call(
                PlatformFailure, "runner", secret, adapter.run, inp.worktree_path, inp.manifest, config
            )
            if platform_call(
                PlatformFailure, "runner", secret, adapter.has_comparable_output, output
            ):
                break
            failed_tree, failure = measured_tree, None
        if tally.repairs >= repair_cap:
            return _abandon("repair_burnout", tally, attempts=tally.repairs)
        tally.repairs += 1
        if failure is None:
            failure = platform_call(
                PlatformFailure, "runner", secret, adapter.describe_runner_output, output
            )
        reply = await _send(conversation, release(RepairFeedback(runner_failure=failure)))

    done = SuccessEvalOutput(
        hypothesis=hypothesis,
        lesson="",
        evaluation_result=None,
        surface_tree=measured_tree,
        attempt_id=attempt_id,
        scored=False,
        check_retries=tally.check_retries,
        repairs=tally.repairs,
    )
    evaluator_config = config.model_copy(update={"env": inp.evaluator_env})
    try:
        result = evaluate_checked(
            adapter, output, inp.worktree_path, inp.manifest, evaluator_config, secret
        )
    except EvaluatorFailure as exc:
        done.failure = exc
        return done
    done.evaluation_result = result
    done.scored = primary_problem(result, inp.policy.objective.primary_metric) is None
    try:
        lesson_reply = await _send(
            conversation,
            release(
                EvaluationFeedback(
                    metrics=result.aggregate_metrics,
                    constraints=dict(result.constraints),
                    evidence_ref=result.evidence_ref,
                    feedback=result.feedback or "",
                )
            ),
            "lesson_malformed",
        )
        done.lesson = lesson_reply.lesson if lesson_reply.lesson.strip() else ""
    except _Malformed:
        pass
    except TurnFailed as exc:
        done.failure = exc
    return done
